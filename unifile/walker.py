"""UniFile -- the one way every scan lists files, and what no scan picks up."""
from __future__ import annotations

import os
import re
import stat
import time
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field, replace

from unifile import companions as belonging
from unifile.cloud_storage import is_cloud_only
from unifile.config import (
    holds_protected,
    is_protected,
    is_protected_itself,
    load_allowed_projects,
    own_protected_names,
    protection_is_damaged,
    real_path,
)
from unifile.fileops import TEMP_SUFFIX, leads_elsewhere, path_key
from unifile.ignore import IgnoreFilter

PARTIAL_EXTS = {"crdownload", "part", "partial", "download", "opdownload", "!ut", "aria2", "bc!"}
TEMP_EXTS = {"tmp", "temp"}  # browsers start downloads with these, but old ones are only clutter
TEMP_SECONDS = 3600

# Why something was left alone, and how one or several of them read after a number.
LABELS = {
    "cloud": ("cloud only", "cloud only"),
    "project": ("project or app", "projects or apps"),
    "protected": ("protected", "protected"),
    "unfinished": ("unfinished", "unfinished"),
    "link": ("link", "links"),
    "ignored": ("on your ignore list", "on your ignore list"),
    "hidden": ("hidden", "hidden"),
    "destination": ("destination folder", "destination folders"),
    "own_rules": ("folder with its own rules", "folders with their own rules"),
    "junk": ("temporary or system file", "temporary or system files"),
    "unreadable": ("unreadable", "unreadable"),
}
_OWN_FOLDER = ".unifile"  # what UniFile keeps next to a library is nobody's business
_LONGEST_PATH = 260 if os.name == "nt" else 4096
_LISTED_PER_REASON = 1000  # counts stay exact, this only bounds what's kept in memory

_PROJECT_NAMES = {
    ".git": "Git project", ".hg": "Mercurial project", ".svn": "Subversion project",
    "package.json": "Node project", "pyproject.toml": "Python project", "cargo.toml": "Rust project",
    "go.mod": "Go project", "pom.xml": "Java project", "build.gradle": "Gradle project",
    "build.gradle.kts": "Gradle project", "cmakelists.txt": "C or C++ project",
    "project.godot": "Godot project", "steam_appid.txt": "Steam game", "unityplayer.dll": "Unity game",
}
_PROJECT_ENDINGS = {
    ".sln": "Visual Studio project", ".slnx": "Visual Studio project", ".csproj": "Visual Studio project",
    ".vcxproj": "Visual Studio project", ".xcodeproj": "Xcode project", ".uproject": "Unreal project",
    ".blend": "Blender project",
}
# Tools fill these by the thousands, and nobody installs an app in one.
_PROJECT_PARTS = {".git", ".hg", ".svn", "node_modules", "__pycache__", ".venv"}
_UNINSTALLER = re.compile(r"unins\d{3}|uninst(all(er)?)?")
_UNINSTALLER_OF = re.compile(r"uninst(?:all(?:er)?)?[ _-]+(.+)")  # "Uninstall Slack"
# Programs among more of these than program files are stray downloads.
_PERSONAL_EXTS = {
    ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".odt", ".ods", ".rtf", ".csv", ".epub",
    ".jpg", ".jpeg", ".heic", ".mp4", ".mov", ".mkv", ".avi", ".mp3", ".m4a", ".flac", ".zip", ".rar", ".7z",
}

# Folders kept whole since UniFile started, with the reason, so they can be allowed one by one.
kept_whole: dict[str, str] = {}


def is_unfinished(name: str, info: os.stat_result, *, only_fresh: bool = False) -> bool:
    """Return whether a file is still being downloaded, copied or edited.

    With *only_fresh*, one that hasn't changed for an hour counts as clutter.
    """
    ext = os.path.splitext(name)[1].lstrip(".").lower()
    fresh = time.time() - info.st_mtime < TEMP_SECONDS
    if ext in TEMP_EXTS:
        return fresh
    return (ext in PARTIAL_EXTS or name.startswith("~$") or name.endswith(TEMP_SUFFIX)) and (fresh or not only_fresh)


@dataclass(frozen=True)
class Project:
    why: str
    installed: bool = False  # moving it breaks it, even as a whole
    unpacked: bool = False  # a program, which can have its uninstaller in a folder inside


def find_project(names: Iterable[str]) -> Project | None:
    """Tell from the names in a folder whether it's a project, an app or a game."""
    lowered = {name.lower(): name for name in names}
    programs = {os.path.splitext(low)[0]: name for low, name in lowered.items() if low.endswith(".exe")}
    personal = sum(os.path.splitext(low)[1] in _PERSONAL_EXTS for low in lowered)
    for stem, name in programs.items():
        named = _UNINSTALLER_OF.fullmatch(stem)
        if _UNINSTALLER.fullmatch(stem) or named and (personal < len(programs) or any(
                named[1].startswith(other) or other.startswith(named[1]) for other in programs if other != stem)):
            return Project(f"Installed app ({name})", installed=True)
    for low, name in lowered.items():
        label = _PROJECT_NAMES.get(low) or _PROJECT_ENDINGS.get(os.path.splitext(low)[1])
        if label:
            return Project(f"{label} ({name})")
    if {"assets", "projectsettings"} <= lowered.keys():
        return Project("Unity project (ProjectSettings)")
    libraries = sum(low.endswith(".dll") for low in lowered)
    if programs and libraries and personal <= len(programs) + libraries:
        return Project("App (a program with its DLL files)", unpacked=True)
    return None


def inside_project(path: str, root: str) -> Project | None:
    """The project or app the file *path* is in by now, looking no further up than *root*."""
    allowed = {path_key(project) for project in load_allowed_projects()}
    folder, top = os.path.dirname(path), path_key(root)
    while path_key(folder) != top and folder != os.path.dirname(folder):
        if path_key(folder) not in allowed:
            project = find_project(os.listdir(folder))
            if project:
                return project
        folder = os.path.dirname(folder)
    return None


def stays_put(path: str) -> tuple[str, str] | None:
    """Why a folder can't be moved as one item, as a reason and its detail, or None.

    An installed app stops working when it moves, however deep in the folder it is. Projects may move
    as a whole, but the folder with the project file can hold an app too.
    """
    if holds_protected(path):
        return "protected", "There's a protected folder in it"
    allowed = {path_key(project) for project in load_allowed_projects()}
    names = own_protected_names()
    pending = [path]
    while pending:
        folder = pending.pop()
        try:
            with os.scandir(folder) as listing:
                entries = list(listing)
        except OSError as exc:
            if isinstance(exc, FileNotFoundError) and len(folder) < _LONGEST_PATH:
                continue  # deleted a moment ago
            return "unreadable", f"Nobody can tell what's in {os.path.relpath(folder, path)}"
        project = None if path_key(folder) in allowed else find_project(entry.name for entry in entries)
        if project and project.installed:
            return "project", project.why + ("" if folder == path else f" in {os.path.relpath(folder, path)}")
        kept = next((entry.name for entry in entries if os.path.normcase(entry.name) in names), None)
        if kept:
            return "protected", f"There's something protected in it ({kept})"
        for entry in entries:
            if entry.name.lower() in _PROJECT_PARTS and not names:
                continue
            try:
                info = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            if not stat.S_ISDIR(info.st_mode) or leads_elsewhere(info):
                continue
            if _misread(entry.name):
                return "unreadable", f"Windows can't open {os.path.relpath(os.path.join(folder, entry.name), path)}"
            pending.append(os.path.join(folder, entry.name))
    return None


def _misread(name: str) -> bool:
    """Whether Windows would open something else: asked for "foo." it takes "foo"."""
    return os.name == "nt" and name.endswith((".", " "))


def describe(counts: Mapping[str, int]) -> str:
    """Say it in one line, such as "2 cloud only, 1 protected". Empty when nothing was left alone."""
    why = {"protected": " (your list of protected folders can't be read)"} if protection_is_damaged() else {}
    return ", ".join(f"{counts[reason]:,} {labels[counts[reason] != 1]}{why.get(reason, '')}"
                     for reason, labels in LABELS.items() if counts.get(reason))


@dataclass(frozen=True)
class LeftAlone:
    path: str
    reason: str
    detail: str = ""


@dataclass
class Skipped:
    """What a walk left alone, and why."""
    counts: Counter = field(default_factory=Counter)
    items: list[LeftAlone] = field(default_factory=list)
    cloud_only: int = 0  # files that weren't left alone, but may only be sorted by name, size and date

    def add(self, path: str, reason: str, detail: str = "") -> None:
        self.counts[reason] += 1
        if self.counts[reason] <= _LISTED_PER_REASON:
            self.items.append(LeftAlone(path, reason, detail))
        if reason == "project":
            kept_whole[path] = detail

    def summary(self) -> str:
        return describe(self.counts)

    def lines(self) -> list[str]:
        """The summary, then each project with the reason, for a scan's log."""
        lines = [f"Left alone: {self.summary()}"] if self.counts else []
        lines += [f"  Kept whole: {item.path} - {item.detail}" for item in self.items if item.reason == "project"]
        if self.cloud_only:
            lines.append(f"Cloud only: {self.cloud_only:,} sorted by name and date, without downloading")
        return lines

    def to_dict(self, limit: int = 200) -> dict:
        # A crowd of hidden files must not push out the few things worth reading.
        order = {"project": 0, "protected": 1, "unreadable": 2}
        items = sorted(self.items, key=lambda item: order.get(item.reason, 3))
        return {"counts": {reason: self.counts[reason] for reason in LABELS if self.counts[reason]},
                "items": [{"path": item.path, "reason": item.reason, "detail": item.detail}
                          for item in items[:limit]]}


@dataclass(frozen=True)
class Found:
    """A file to work with. Opening one that is ``cloud`` would download it."""
    path: str
    info: os.stat_result
    cloud: bool = False
    companions: tuple[str, ...] = ()  # what goes where it goes, when the walk was asked to keep them together

    @property
    def name(self) -> str:
        return os.path.basename(self.path)


@dataclass
class Folder:
    path: str
    depth: int  # 0 is the folder the scan started in
    files: list[Found] = field(default_factory=list)
    folders: list[str] = field(default_factory=list)
    left: set[str] = field(default_factory=set)  # why things right in it were left alone. Settled when the walk ends.


@dataclass
class _Verdict:
    path: str
    is_folder: bool = False
    found: Found | None = None
    reason: str = ""  # why it's left alone, or "gone"
    detail: str = ""


class Walk:
    """List the files under *root* that a scan may use, then say in ``skipped`` what it left alone.

    Links and mounted folders, protected and ignored paths, unfinished downloads, files that are
    only in the cloud and whole projects or apps are never picked up. The folder the scan starts in
    was picked by the user, so it's always read, even when it's a project or protected itself.

    ``hidden`` includes hidden files. ``clutter`` includes unfinished downloads nobody touched for
    an hour. ``cloud`` includes files that are only in the cloud, marked as such.
    ``leave(path, name, is_folder)`` returns a further reason to leave something alone.
    ``together`` lists subtitles, sidecars and the like as companions of their main file instead of on
    their own, except where ``together(path, main)`` returns False.
    """

    def __init__(self, root: str | os.PathLike[str], *, depth: int | None = None, hidden: bool = False,
                 clutter: bool = False, cloud: bool = False, ignore: IgnoreFilter | None = None,
                 leave: Callable[[str, str, bool], str | None] | None = None,
                 protected: Callable[[str], bool] = is_protected, cancel: Callable[[], bool] | None = None,
                 skipped: Skipped | None = None, together: Callable[[str, str], bool] | None = None):
        self.root = os.path.normpath(os.fspath(root))
        self.skipped = Skipped() if skipped is None else skipped
        self._depth = depth
        self._hidden, self._clutter, self._cloud = hidden, clutter, cloud
        self._ignore = ignore if ignore is not None else IgnoreFilter.from_directory(self.root)
        self._leave = leave
        self._together = together
        # Everything in a protected folder counts as protected. Whoever starts there wants to see what's
        # inside, so only what is protected in its own right stays out.
        inside = protected(self.root) or protected(real_path(self.root))
        self._protected = is_protected_itself if inside else protected
        self._cancel = cancel
        self._allowed = {path_key(path) for path in load_allowed_projects()}

    def __iter__(self) -> Iterator[Found]:
        for folder in self.folders():
            yield from folder.files

    def folders(self) -> Iterator[Folder]:
        """Yield each folder before the ones inside it. Raises OSError when the first can't be read."""
        pending: list[tuple[str, int, Folder | None]] = [(self.root, 0, None)]
        while pending:
            path, depth, parent = pending.pop()
            try:
                with os.scandir(path) as listing:
                    entries = sorted(listing, key=lambda entry: entry.name.casefold())
            except OSError as exc:
                if path == self.root:
                    raise
                self._leave_alone(parent, path, "unreadable", exc.strerror or "")
                continue
            if depth and path_key(path) not in self._allowed:
                project = find_project(entry.name for entry in entries)
                if project:
                    self._leave_alone(parent, path, "project", project.why)
                    continue
            folder = Folder(path, depth)
            downloads = [entry.name.lower() for entry in entries if entry.name.lower().endswith(".part")]
            verdicts = {}
            for entry in entries:
                if self._cancel and self._cancel():
                    return
                if entry.name == _OWN_FOLDER:
                    folder.left.add("own_library")
                    continue
                verdicts[entry.name] = self._judge(entry, path, downloads)
            if self._together:
                self._join(path, verdicts)
            for verdict in verdicts.values():
                if verdict.reason == "gone":
                    folder.left.add("gone")  # since the folder was listed, or so it says
                elif verdict.reason:
                    self._leave_alone(folder, verdict.path, verdict.reason, verdict.detail)
                elif verdict.found:
                    folder.files.append(verdict.found)
                    self.skipped.cloud_only += verdict.found.cloud
                else:
                    folder.folders.append(verdict.path)
            yield folder
            if self._depth is None or depth < self._depth:
                pending.extend((inside, depth + 1, folder) for inside in reversed(folder.folders))

    def _leave_alone(self, folder: Folder | None, path: str, reason: str, detail: str = "") -> None:
        self.skipped.add(path, reason, detail)
        if folder is not None:
            folder.left.add(reason)

    def _join(self, folder: str, verdicts: dict[str, _Verdict]) -> None:
        """Give each main file its companions. They stay where they are when it does."""
        files = [name for name, verdict in verdicts.items() if not verdict.is_folder]
        folders = [name for name, verdict in verdicts.items() if verdict.is_folder]
        for name, main in belonging.owners(folder, files, folders).items():
            its, mains = verdicts[name], verdicts[main]
            if its.reason not in ("", "cloud") or mains.reason in ("gone", "junk") \
                    or not self._together(its.path, mains.path):
                continue
            if mains.found is None:
                its.reason, its.detail = mains.reason, f"Stays with {main}"
                continue
            mains.found = replace(mains.found, companions=(*mains.found.companions, its.path))
            del verdicts[name]

    def _judge(self, entry: os.DirEntry, folder: str, downloads: list[str]) -> _Verdict:
        path = os.path.join(folder, entry.name)
        if _misread(entry.name):
            return _Verdict(path, reason="unreadable", detail="Windows can't open this name")
        is_folder = False
        try:
            listed = entry.stat(follow_symlinks=False)
            is_folder = stat.S_ISDIR(listed.st_mode)
            cloud = is_cloud_only(entry.name, getattr(listed, "st_file_attributes", 0), is_folder)
            reason = self._reason(path, entry.name, listed, is_folder)
            if reason is None and cloud and (is_folder or not self._cloud):
                reason = "cloud"
            if reason is None and not is_folder:
                # A listing can be behind for a file with a second name or one being written. For a file
                # that's only in the cloud it's all there is to go by.
                info = listed if cloud else os.lstat(path)
                if self._unfinished(entry.name, info, downloads):
                    reason = "unfinished"
                else:
                    reason = self._leave(path, entry.name, False) if self._leave else None
                if reason is None:
                    return _Verdict(path, found=Found(path, info, cloud))
        except FileNotFoundError:
            if len(path) >= _LONGEST_PATH:
                return _Verdict(path, is_folder, reason="unreadable", detail="Windows can't open this name")
            return _Verdict(path, is_folder, reason="gone")
        except OSError as exc:
            return _Verdict(path, is_folder, reason="unreadable", detail=exc.strerror or "")
        return _Verdict(path, is_folder, reason=reason or "")

    def _reason(self, path: str, name: str, info: os.stat_result, is_folder: bool) -> str | None:
        """Why *path* is left alone whatever is in it, or None."""
        if leads_elsewhere(info):
            return "link"
        if not is_folder and not stat.S_ISREG(info.st_mode):
            return "unreadable"
        if not self._hidden and is_hidden(name, info, is_folder):
            return "hidden"
        if self._protected(path):
            return "protected"
        if self._ignore.has_rules and self._ignore.is_ignored(os.path.relpath(path, self.root), is_folder):
            return "ignored"
        return self._leave(path, name, True) if is_folder and self._leave else None

    def _unfinished(self, name: str, info: os.stat_result, downloads: list[str]) -> bool:
        if is_unfinished(name, info, only_fresh=self._clutter):
            return True
        if info.st_size or not downloads:
            return False
        # Firefox holds the final name with an empty file while "name.random.ext.part" fills up.
        stem, ext = os.path.splitext(name.lower())
        return any(part.startswith(stem) and part.endswith(f"{ext}.part") for part in downloads)


def companions_in(folder: str, together: Callable[[str, str], bool] = lambda _path, _main: True
                  ) -> dict[str, tuple[str, ...]]:
    """Return the companions of each file right in *folder* that has some, by the file's ``path_key``."""
    try:
        return {path_key(found.path): found.companions
                for found in Walk(folder, depth=0, cloud=True, together=together) if found.companions}
    except OSError:
        return {}


def is_hidden(name: str, info: os.stat_result, is_folder: bool = False) -> bool:
    attributes = getattr(info, "st_file_attributes", 0)
    return (name.startswith(".") or is_folder and name.startswith("$")
            or bool(attributes & stat.FILE_ATTRIBUTE_HIDDEN))


def every_file(root: str | os.PathLike[str], closed: set[str] | None = None) -> dict[str, tuple[int, int]]:
    """Size and change time of every file under *root*, also those no scan picks up.

    For telling what was there before watching started from what arrives later, whatever becomes of
    the reason it was left alone. What couldn't be read is added to *closed*. *root* can be a file too.
    """
    found: dict[str, tuple[int, int]] = {}
    unread = set() if closed is None else closed
    pending = [os.path.normpath(os.fspath(root))]
    while pending:
        folder = pending.pop()
        try:
            with os.scandir(folder) as listing:
                entries = list(listing)
        except NotADirectoryError:
            try:
                info = os.lstat(folder)
                found[folder] = (info.st_size, info.st_mtime_ns)
            except OSError:
                unread.add(folder)
            continue
        except OSError:
            unread.add(folder)
            continue
        for entry in entries:
            path = os.path.join(folder, entry.name)
            if _misread(entry.name):
                continue
            try:
                info = os.lstat(path)
            except FileNotFoundError:
                continue
            except OSError:
                unread.add(path)
                continue
            if leads_elsewhere(info):
                continue
            if stat.S_ISDIR(info.st_mode):
                pending.append(path)
            else:
                found[path] = (info.st_size, info.st_mtime_ns)
    return found
