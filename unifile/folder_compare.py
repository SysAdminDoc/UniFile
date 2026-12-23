"""UniFile -- which folders hold exactly the same, and what a folder has that a library doesn't.

Both go by the contents of the files. Names and sizes only save reading files that can't be the same.
"""
from __future__ import annotations

import hashlib
import os
import stat
from collections import Counter, defaultdict
from collections.abc import Callable, Container, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from unifile.duplicates import ProgressiveDuplicateDetector, ScanCancelled, outer_folder
from unifile.fileops import leads_elsewhere, path_key
from unifile.walker import Found, Skipped, Walk, every_file


@dataclass
class Contents:
    """Everything in a folder, by the path inside it."""
    files: dict[str, os.stat_result] = field(default_factory=dict)
    folders: list[str] = field(default_factory=list)  # each one before those inside it
    whole: bool = True  # False when there's a link in it, or something that can't be read

    def identity(self) -> tuple[int, int, str]:
        """Return size, date and number of it all, like the identity of a file.

        Folders whose files are all hard links to each other have the same number.
        """
        number = hashlib.sha256()
        for name in sorted(self.files, key=os.path.normcase):
            info = self.files[name]
            number.update(f"{os.path.normcase(name)}|{info.st_dev}-{info.st_ino}\n".encode("utf-8", "replace"))
        return (sum(info.st_size for info in self.files.values()),
                max((info.st_mtime_ns for info in self.files.values()), default=0), number.hexdigest())


def contents(folder: str, keep_going: Callable[[], None] = lambda: None) -> Contents:
    """List what's in *folder* now. Links are left out."""
    found = Contents()
    pending = [""]
    while pending:
        inside = pending.pop()
        try:
            with os.scandir(os.path.join(folder, inside)) as listing:
                paths = {os.path.join(inside, entry.name): entry.path for entry in listing}
        except OSError:
            found.whole = False
            continue
        for name, path in paths.items():
            keep_going()
            try:
                info = os.lstat(path)  # the listing itself doesn't have the file number
            except OSError:
                found.whole = False
                continue
            if leads_elsewhere(info):
                found.whole = False
            elif stat.S_ISDIR(info.st_mode):
                found.folders.append(name)
                pending.append(name)
            else:
                found.files[name] = info
    return found


def _name(path: str) -> str:
    return os.path.normcase(os.path.basename(path))


# Identical folders -------------------------------------------------------------

def identical_folders(root: str, sizes: Mapping[str, int], copies: Container[str], content: Callable[[str], Any],
                      keep_going: Callable[[], None] = lambda: None) -> list[list[str]]:
    """Group the folders below *root* that are the same through every level: names, files and empty folders.

    *sizes* has every file a walk of *root* found, and *copies* the ones known to have a copy. *content* returns the
    same value for files with the same bytes, and None for one that's like no other or can't be read. Only the
    outermost folders are returned, and only those holding one of the *copies*. A folder with something in it that
    the walk left out is never the same as another.
    """
    files: dict[str, list[str]] = {root: []}  # what's right in each folder
    inside: dict[str, list[str]] = {root: []}

    def add(folder: str) -> None:
        if folder not in files:
            files[folder], inside[folder] = [], []
            add(os.path.dirname(folder))
            inside[os.path.dirname(folder)].append(folder)

    for path in sizes:
        add(os.path.dirname(path))
        files[os.path.dirname(path)].append(path)

    def number(folders: Iterable[str], value: Callable[[str], Any]) -> dict[str, int]:
        """Give folders with the same names and values in them the same number."""
        numbers: dict[str, int] = {}
        known: dict[Any, int] = {}
        for folder in folders:
            keep_going()
            if not all(below in numbers for below in inside[folder]):
                continue
            values = []
            for path in files[folder]:
                values.append((_name(path), value(path)))
                if values[-1][1] is None:
                    break
            else:
                key = (tuple(sorted(values, key=lambda named: named[0])),
                       tuple(sorted((_name(below), numbers[below]) for below in inside[folder])))
                numbers[folder] = known.setdefault(key, len(known))
        return numbers

    inner_first = sorted(files, key=len, reverse=True)
    counts: dict[str, int] = {}  # files in a folder, through every level
    weights: dict[str, int] = {}  # the same with the folders, so that one always counts for more than any in it
    holds: dict[str, bool] = {}
    for folder in inner_first:
        files[folder].sort(key=sizes.__getitem__, reverse=True)  # the small ones may not have been read yet
        counts[folder] = len(files[folder]) + sum(counts[below] for below in inside[folder])
        weights[folder] = len(files[folder]) + sum(weights[below] + 1 for below in inside[folder])
        holds[folder] = any(path in copies for path in files[folder]) or any(holds[below] for below in inside[folder])
    alike = number(inner_first, sizes.__getitem__)
    twins = Counter(alike.values())
    same = number([folder for folder in inner_first if twins[alike[folder]] > 1], content)

    groups: dict[int, list[str]] = defaultdict(list)
    for folder, value in same.items():
        if holds[folder]:
            groups[value].append(folder)
    listed: set[str] = set()
    result = []
    for members in sorted(groups.values(), key=lambda members: weights[members[0]], reverse=True):
        if len(members) < 2 or all(outer_folder(folder, listed) for folder in members):
            continue
        shapes = defaultdict(list)
        for folder in members:
            now = contents(folder, keep_going)
            if now.whole and len(now.files) == counts[folder] and all(
                    os.path.join(folder, name) in sizes for name in now.files):
                shapes[frozenset(map(os.path.normcase, now.folders))].append(folder)
        for folders in shapes.values():
            if len(folders) > 1 and not all(outer_folder(folder, listed) for folder in folders):
                result.append(sorted(folders))
                listed.update(folders)
    return result


# A folder against a library ----------------------------------------------------

MISSING, DIFFERENT, IDENTICAL, UNCHECKED = "missing", "different", "identical", "unchecked"


@dataclass(slots=True)
class Compared:
    """One file of the folder and what the library has of it."""
    path: str
    size: int
    status: str
    other: str = ""  # the library's file it was held against, or one that only has its name
    why: str = ""    # why it couldn't be checked


@dataclass
class Comparison:
    folder: str
    library: str
    files: list[Compared]
    skipped: Skipped          # what was left alone in the folder
    library_skipped: Skipped


@dataclass
class _AllSkipped(Skipped):
    """What a walk left alone, all of it and not only the first ones."""
    paths: list[tuple[str, str]] = field(default_factory=list)

    def add(self, path: str, reason: str, detail: str = "") -> None:
        super().add(path, reason, detail)
        self.paths.append((path, reason))


def _left_alone(skipped: _AllSkipped, others: Iterable[str], keep_going: Callable[[], None]) -> dict[str | int, str]:
    """Return the files among what was left alone, each by its name and by its size, except for *others*.

    What a link leads to and what's in a folder that's only in the cloud isn't looked up.
    """
    found: dict[str | int, str] = {}
    known = set(map(path_key, others))
    for left, reason in skipped.paths:
        keep_going()
        if reason == "other side":
            continue
        files = {} if reason in ("link", "cloud") else every_file(left)
        for path in files or [left]:
            if path_key(path) not in known:
                found[_name(path)] = path
                if path in files:
                    found[files[path][0]] = path
    return found


def compare(folder: str, library: str, *, store: Any = None, cancel: Callable[[], bool] | None = None,
            log_cb: Callable[[str], None] | None = None,
            progress_cb: Callable[[int, int], None] | None = None) -> Comparison:
    """Say for every file in *folder* whether the library has it, whatever it's called and wherever it is there.

    A file whose contents aren't in the library is different when the library has a file with its name in the same
    place, and missing otherwise. One that can't be compared is never called missing, and neither is one with the name
    or size of a library file that was left alone. Either folder can be inside the other. Raises ValueError when
    they're the same one, and ScanCancelled when it's told to stop.
    """
    places = [path_key(os.path.realpath(path)) for path in (folder, library)]
    if places[0] == places[1]:
        raise ValueError("Those two are the same folder.")

    def keep_going() -> None:
        if cancel and cancel():
            raise ScanCancelled

    def walk(root: str, other: str) -> tuple[dict[str, Found], _AllSkipped]:
        def leave(path: str, _name: str, is_folder: bool) -> str | None:
            return "other side" if is_folder and path_key(os.path.realpath(path)) == other else None

        skipped = _AllSkipped()
        found = {item.path: item for item in Walk(root, hidden=True, cloud=True, leave=leave, cancel=cancel,
                                                  skipped=skipped)}
        keep_going()
        return found, skipped

    folder, library = os.path.normpath(folder), os.path.normpath(library)
    (mine, skipped), (theirs, library_skipped) = walk(folder, places[1]), walk(library, places[0])
    by_size: dict[int, list[str]] = defaultdict(list)
    by_name: dict[str, list[str]] = defaultdict(list)
    for path, item in theirs.items():
        by_size[item.info.st_size].append(path)
        by_name[_name(path)].append(path)
    wanted = {item.info.st_size for item in mine.values() if not item.cloud}
    detector = ProgressiveDuplicateDetector(enable_perceptual=False, enable_audio=False, store=store)
    groups = detector.detect(
        [(path, item.info.st_size) for found in (mine, theirs) for path, item in found.items()
         if not item.cloud and item.info.st_size in wanted and item.info.st_size in by_size],
        log_cb, progress_cb, cancel)
    copies: dict[int, list[str]] = defaultdict(list)
    for path, info in groups.items():
        if path in theirs:
            copies[info.group_id].append(path)

    def spot(path: str, root: str) -> str:
        return os.path.normcase(os.path.relpath(path, root))

    def unchecked(path: str) -> bool:
        return theirs[path].cloud or path in detector.unreadable

    result = []
    kept_in: dict[str, set[str]] = defaultdict(set)  # the library folders that hold what's in each folder
    for path, item in mine.items():
        entry = Compared(path, item.info.st_size, MISSING)
        result.append(entry)
        same = by_size[0] if not entry.size else copies[groups[path].group_id] if path in groups else []
        if item.cloud:
            entry.status, entry.why = UNCHECKED, "It's only in the cloud."
        elif same:
            entry.status = IDENTICAL
            entry.other = max(same, key=lambda other: (spot(other, library) == spot(path, folder),
                                                       _name(other) == _name(path)))
            kept_in[os.path.dirname(path)].add(os.path.dirname(entry.other))
        elif path in detector.unreadable:
            entry.status, entry.why = UNCHECKED, "It couldn't be read."
        elif closed := next(filter(unchecked, by_size[entry.size]), ""):
            entry.status, entry.other = UNCHECKED, closed
            entry.why = "A library file of the same size couldn't be read."

    def counterpart(path: str) -> str:
        """Return the library's file with the same name in the same place, or an empty text."""
        here = os.path.dirname(path)
        named = by_name.get(_name(path), [])
        return next((other for other in named if spot(other, library) == spot(path, folder)), "") or next(
            (other for other in named
             if _name(os.path.dirname(other)) == _name(here) or os.path.dirname(other) in kept_in[here]), "")

    for entry in result:
        if entry.status == MISSING and (other := counterpart(entry.path)):
            entry.status, entry.other = DIFFERENT, other
    missing = [entry for entry in result if entry.status == MISSING]
    left = _left_alone(library_skipped, mine, keep_going) if missing else {}
    for entry in missing:
        if other := left.get(entry.size) or left.get(_name(entry.path)):
            entry.status, entry.other = UNCHECKED, other
            entry.why = "A library file with the same name or size was left alone."
        else:
            entry.other = next(iter(by_name.get(_name(entry.path), [])), "")
    return Comparison(folder, library, result, skipped, library_skipped)
