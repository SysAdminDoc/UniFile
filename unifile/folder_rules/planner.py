"""UniFile -- folder rules: decide what would happen to every file, without touching one."""
from __future__ import annotations

import os
import re
from collections.abc import Callable, Iterable
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from unifile.archive_indexer import _DEFAULT_MAX_TOTAL_SIZE, _is_archive
from unifile.cloud_storage import is_placeholder_file
from unifile.config import is_protected
from unifile.folder_rules.activity import Activity, born, path_key
from unifile.folder_rules.conditions import rule_matches
from unifile.folder_rules.facts import FileFacts
from unifile.folder_rules.fileops import drive_of, missing_drive, split_arguments, zip_holds
from unifile.folder_rules.model import Problem, folder_problem, rule_fingerprint, set_problems, tag_problems
from unifile.folder_rules.shared import written_out
from unifile.folder_rules.tokens import Expander, MissingValue, Uncertain, fill_counter, has_counter
from unifile.ignore import IgnoreFilter
from unifile.ocr import OcrStopped
from unifile.walker import Skipped, Walk, every_file

MAX_PATH = 259
_CONTENT_FIELDS = {"content", "taken", "artist", "album", "title", "genre", "camera", "author", "width", "height",
                   "duration", "pages", "doc_date", "amount", "vendor"}
_CONTENT_TAG = re.compile(r"\{\s*(?:" + "|".join(sorted(_CONTENT_FIELDS)) + r")\b", re.IGNORECASE)

FileEntry = tuple[str, os.stat_result]


@dataclass
class Step:
    """One planned action. ``replace`` means the old file at ``dst`` is recycled first."""
    op: str
    src: str
    dst: str = ""
    rule: str = ""
    rule_key: str = ""
    text: str = ""
    args: list[str] = field(default_factory=list)
    replace: bool = False
    old_size: int = -1  # what the file it replaces looked like
    old_mtime: int = 0


@dataclass
class FilePlan:
    """The outcome for one file: ready, handled, nothing, ignored, blocked, waiting or busy."""
    path: str
    size: int
    mtime: int
    status: str = "nothing"
    message: str = ""
    steps: list[Step] = field(default_factory=list)
    rules: list[str] = field(default_factory=list)
    rule_keys: list[str] = field(default_factory=list)
    drive: str = ""  # the one a waiting file needs


@dataclass
class FolderPlan:
    ruleset: dict[str, Any]
    files: list[FilePlan] = field(default_factory=list)
    problems: list[Problem] = field(default_factory=list)

    @property
    def ready(self) -> list[FilePlan]:
        return [item for item in self.files if item.status == "ready"]


class _Blocked(Exception):
    """This file can't be handled as the rule asks, and nothing may happen to it."""


class _DriveAway(_Blocked):
    """The destination is on a drive that isn't connected. The file waits for it."""

    def __init__(self, drive: str):
        super().__init__(f"Waiting for {drive}")
        self.drive = drive


def scan_files(ruleset: dict[str, Any], *, other_roots: Iterable[str] = (),
               cancel: Callable[[], bool] | None = None, skipped: Skipped | None = None) -> list[FileEntry]:
    """List the files a rule set may touch. What was left alone, and why, goes into *skipped*."""
    root = os.path.normpath(ruleset["folder"])
    ignored = IgnoreFilter.from_directory(root)
    for pattern in ruleset["skip"]:
        ignored.add_pattern(pattern)
    own_rules = {path_key(path) for path in other_roots} - {path_key(root)}
    walk = Walk(root, depth=None if ruleset["subfolders"] else 0, ignore=ignored, protected=is_protected,
                cancel=cancel, skipped=skipped,
                leave=lambda path, _name, is_folder: "own_rules" if is_folder and path_key(path) in own_rules else None)
    return [(found.path, found.info) for found in walk]


def files_there(ruleset: dict[str, Any]) -> list[FileEntry]:
    """List every file the rules could ever come to see, also the ones they leave alone for now.

    A folder stops being a project when its package.json goes, and a skipped name can be taken off
    the list. The files that turn up then were there all along.
    """
    root = os.path.normpath(ruleset["folder"])
    if ruleset["subfolders"]:
        paths = list(every_file(root))
    else:
        with os.scandir(root) as listing:
            paths = [os.path.join(root, entry.name) for entry in listing if not entry.is_dir()]
    found = []
    for path in paths:
        try:
            found.append((path, os.lstat(path)))
        except OSError:
            continue  # gone again already
    os.stat(root)  # fails when the drive went away meanwhile, and half a list would be worse than none
    return found


class Planner:
    """Work out every step for the files of one rule set."""

    def __init__(self, ruleset: dict[str, Any], tags: list[dict[str, str]], *,
                 handled: dict[str, set[tuple[str, int, int]]] | None = None, now: datetime | None = None,
                 cancel: Callable[[], bool] | None = None):
        from unifile.cli_scan import _effective_categories
        from unifile.files import _build_ext_map

        self.ruleset = ruleset
        self.root = os.path.normpath(ruleset["folder"])
        self.handled = handled or {}
        self.now = now or datetime.now()
        self.cancel = cancel
        self.categories = _effective_categories(Path(self.root))
        self._ext_map = _build_ext_map(self.categories)
        self.expander = Expander(tags, self.category, self.now)
        self.rules = [(rule, rule_fingerprint(rule)) for rule in ruleset["rules"] if rule["enabled"]]
        self._reads_content = any(
            any(row["field"] in _CONTENT_FIELDS for row in rule["conditions"] + rule["except"])
            or any(action["type"] in ("compress", "extract") or any(map(_CONTENT_TAG.search, action.values()))
                   for action in rule["actions"])
            for rule, _key in self.rules) or any(_CONTENT_TAG.search(tag.get("source", "")) for tag in tags)
        self._reserved: set[str] = set()
        self._away: dict[str, bool] = {}

    def category(self, facts: FileFacts) -> str:
        return self._ext_map.get(facts.ext, "Other")

    def category_folder(self, facts: FileFacts, where: str) -> str:
        from unifile.cli_scan import _destination_for_category
        root = None if where == "library" else Path(self.root)
        return os.path.normpath(_destination_for_category(self.category(facts), self.categories, Path(self.root), root))

    def plan_file(self, path: str, info: os.stat_result) -> FilePlan:
        plan = FilePlan(path, info.st_size, info.st_mtime_ns)
        if self._reads_content:
            if is_placeholder_file(path):  # it was still here when the folder was listed
                plan.status, plan.message = "blocked", "It's only in the cloud, and opening it would download it."
                return plan
            try:
                with open(path, "rb") as handle:
                    handle.read(1)
            except OSError:
                # An unreadable file would look empty and could match "doesn't contain".
                plan.status, plan.message = "busy", "The file can't be read right now."
                return plan
        reserved_before = set(self._reserved)
        try:
            _FileWalk(self, plan, FileFacts(path, self.root, info, cancel=self.cancel)).walk()
        except (_Blocked, MissingValue) as exc:
            plan.status, plan.message, plan.steps = "blocked", str(exc), []
            if isinstance(exc, _DriveAway):
                plan.status, plan.drive = "waiting", exc.drive
            self._reserved = reserved_before
        return plan

    # Choosing a free destination -------------------------------------------
    def _free(self, path: str) -> bool:
        return path_key(path) not in self._reserved and not os.path.lexists(path)

    def check_drive(self, path: str) -> None:
        drive = drive_of(path)
        if drive not in self._away:  # asking for a network share that's off takes seconds
            self._away[drive] = bool(missing_drive(path))
        if self._away[drive]:
            raise _DriveAway(drive)

    def _check_destination(self, path: str) -> None:
        if is_protected(path):
            raise _Blocked("The destination is a protected system location.")
        if os.name == "nt" and len(path) > MAX_PATH:
            raise _Blocked("The new path would be longer than Windows allows.")

    def place(self, folder: str, name: str, clash: str, current: str) -> tuple[str, bool]:
        """Return the destination and whether the file there gets replaced."""
        self.check_drive(folder)
        if has_counter(name):
            candidates = (os.path.join(folder, fill_counter(name, n)) for n in range(1, 1_000_000))
        else:
            stem, ext = os.path.splitext(name)
            wanted = os.path.join(folder, name)
            taken = path_key(wanted) != path_key(current) and not self._free(wanted)
            if taken and clash == "skip":
                raise _Blocked("A file with that name is already there.")
            if taken and clash == "replace" and path_key(wanted) not in self._reserved and os.path.isfile(wanted):
                self._check_destination(wanted)
                self._reserved.add(path_key(wanted))
                return wanted, True
            candidates = (os.path.join(folder, f"{stem} ({n}){ext}" if n else name) for n in range(1_000_000))
        for path in candidates:
            if path_key(path) == path_key(current) or self._free(path):
                self._check_destination(path)
                self._reserved.add(path_key(path))
                return path, False
        raise _Blocked("No free name was found.")


class _FileWalk:
    """Follow one file through the rules, tracking where it would be after each step."""

    def __init__(self, planner: Planner, plan: FilePlan, facts: FileFacts):
        self.planner = planner
        self.plan = plan
        self.facts = facts
        self.rule_name = ""
        self.rule_key = ""
        self.done_before = planner.handled.get(path_key(plan.path), set())
        # A move and a rename in a row become one step: (folder, name, clash).
        self.pending: tuple[str, str, str] | None = None
        self.shortcuts: list[Step] = []

    def walk(self) -> None:
        plan, ruleset = self.plan, self.planner.ruleset
        claimed = False
        for rule, key in self.planner.rules:
            self.facts.pages = rule["pages"]
            try:
                if not rule_matches(rule, self.facts, self.planner.now):
                    continue
            except Uncertain:
                plan.rules.append(rule["name"])
                raise
            claimed = True
            if (key, plan.size, plan.mtime) in self.done_before:
                plan.rules.append(rule["name"])
                plan.message = "Already handled by this rule."
                if plan.status == "nothing":
                    plan.status = "handled"
            else:
                self._start(rule["name"], key)
                for action in rule["actions"]:
                    self._act(action)
                self._settle()
            last = rule["actions"][-1]["type"]
            if last == "ignore" and not plan.steps:
                plan.status = "ignored"
            if not rule["continue"] or last in ("recycle", "ignore"):
                break
        if not claimed and ruleset["unmatched"] != "leave" and path_key(self.facts.folder) == path_key(self.planner.root):
            key = f"unmatched-{ruleset['unmatched']}"
            if (key, plan.size, plan.mtime) in self.done_before:
                plan.status, plan.message = "handled", "Already sorted by category."
            else:
                self._start("No rule matched", key)
                self._act({"type": "category", "where": ruleset["unmatched"]})
                self._settle()
        for step in self.shortcuts:
            step.src = self.facts.path
            plan.steps.append(step)
        if plan.steps:
            plan.status, plan.message = "ready", ""
        elif plan.status == "nothing":
            plan.message = "Already in the right place." if claimed or plan.rules else "No rule matches."

    def _start(self, name: str, key: str) -> None:
        self.rule_name, self.rule_key = name, key
        self.plan.rules.append(name)
        self.plan.rule_keys.append(key)

    def _add(self, op: str, **values: Any) -> None:
        if values.get("replace"):
            with suppress(OSError):
                old = os.lstat(values["dst"])
                values |= {"old_size": old.st_size, "old_mtime": old.st_mtime_ns}
        self.plan.steps.append(Step(op, self.facts.path, rule=self.rule_name, rule_key=self.rule_key, **values))

    def _settle(self) -> None:
        """Turn a pending move or rename into a step."""
        if self.pending is None:
            return
        folder, name, clash = self.pending
        self.pending = None
        path, replace = self.planner.place(folder, name, clash, self.facts.path)
        if path_key(path) == path_key(self.facts.path):
            # Same place. Only a change of capitals in the file name itself counts.
            path = os.path.join(self.facts.folder, os.path.basename(path))
        if path != self.facts.path:
            self._add("move", dst=path, replace=replace)
            self.facts = self.facts.moved_to(path)

    def _relocate(self, clash: str, folder: str | None = None, name: str | None = None) -> None:
        old_folder, old_name, _clash = self.pending or (self.facts.folder, self.facts.filename, "")
        self.pending = (folder or old_folder, name or old_name, clash)

    def _renamed(self) -> FileFacts:
        """Return the facts with a pending new name, so later tags see it."""
        if self.pending is None or has_counter(self.pending[1]):
            return self.facts
        return self.facts.moved_to(os.path.join(self.facts.folder, self.pending[1]))

    def _act(self, action: dict[str, str]) -> None:
        kind = action["type"]
        expand = self.planner.expander
        clash = action.get("clash") or "number"
        if kind == "move":
            self._relocate(clash, folder=expand.folder(action["folder"], self._renamed()))
            return
        if kind == "category":
            self._relocate(clash, folder=self.planner.category_folder(self.facts, action.get("where", "here")))
            return
        if kind == "rename":
            if self.pending and has_counter(self.pending[1]):
                self._settle()
            self._relocate(clash, name=expand.filename(action["name"], self._renamed()))
            return
        self._settle()
        if kind == "copy":
            self._copy(expand.folder(action["folder"], self.facts), clash)
        elif kind == "recycle":
            self._add("recycle")
        elif kind in ("compress", "extract"):
            self._archive(kind, expand.folder(action["folder"], self.facts))
        elif kind == "shortcut":
            folder = expand.folder(action["folder"], self.facts)
            suffix = ".lnk" if os.name == "nt" else ""
            if path_key(folder) != path_key(self.facts.folder):
                path, _replace = self.planner.place(folder, self.facts.filename + suffix, "number", "")
                self.shortcuts.append(Step("shortcut", "", path, self.rule_name, self.rule_key))
        elif kind == "notify":
            self._add("notify", text=expand.expand(action["message"], self.facts, kind="text"))
        elif kind == "run":
            parts = split_arguments(action.get("args", "")) or ["{path}"]
            self._add("run", text=action["program"].strip(),
                      args=[expand.expand(part, self.facts, kind="text") for part in parts])
        elif kind in ("open", "print"):
            self._add(kind)

    def _archive(self, kind: str, folder: str) -> None:
        # Stopping the whole file matters here: the next action may well recycle the original.
        if kind == "extract":
            if not _is_archive(self.facts.filename):
                raise _Blocked("It isn't an archive UniFile can extract.")
            self.planner.check_drive(folder)
            self.planner._check_destination(folder)
            self._add("extract", dst=folder)
            return
        if self.facts.ext.lower() == "zip":
            raise _Blocked("It's a ZIP already.")
        if self.plan.size > _DEFAULT_MAX_TOTAL_SIZE:
            raise _Blocked(f"It's over {_DEFAULT_MAX_TOTAL_SIZE // 1024**3} GB, the most UniFile puts in an archive.")
        self.planner.check_drive(folder)
        stem = os.path.splitext(self.facts.filename)[0]
        for number in range(1_000_000):  # the names it would have had the last time
            path = os.path.join(folder, f"{stem} ({number}).zip" if number else f"{stem}.zip")
            if not os.path.lexists(path):
                break
            if zip_holds(path, self.facts.source, self.facts.filename):
                return
        path, _replace = self.planner.place(folder, stem + ".zip", "number", "")
        self._add("compress", dst=path)

    def _copy(self, folder: str, clash: str) -> None:
        if path_key(folder) == path_key(self.facts.folder):
            return  # a copy next to the original would be copied again, forever
        self.planner.check_drive(folder)
        wanted = os.path.join(folder, self.facts.filename)
        try:
            info = os.stat(wanted)
            if info.st_size == self.plan.size and abs(info.st_mtime_ns - self.plan.mtime) < 2_000_000_000:
                return  # the same copy is already there
        except OSError:
            pass
        path, replace = self.planner.place(folder, self.facts.filename, clash, "")
        self._add("copy", dst=path, replace=replace)


def plan_folder(ruleset: dict[str, Any], tags: list[dict[str, str]], *, activity: Activity | None = None,
                redo: bool = False, files: list[FileEntry] | None = None, other_roots: Iterable[str] = (),
                now: datetime | None = None, cancel: Callable[[], bool] | None = None,
                shared: dict[str, Any] | None = None) -> FolderPlan:
    """Plan a whole folder. A folder with a broken rule gets problems and no steps.

    Skipping only the broken rule would let its files fall through to a later rule,
    which could be the one that recycles things. *shared* is the document with the
    shared lists and folders, and the plan's rule set has them written out.
    """
    active = {**ruleset, "rules": [rule for rule in ruleset["rules"] if rule["enabled"]]}
    problems = set_problems(active, tags, shared) + tag_problems(tags, shared)
    ruleset = written_out(ruleset, shared)
    result = FolderPlan(ruleset, problems=problems)
    if folder_problem(ruleset["folder"]):
        return result
    if files is None:
        files = scan_files(ruleset, other_roots=other_roots, cancel=cancel)
    if result.problems:
        return result
    handled = activity.handled(ruleset["id"]) if activity and not redo else {}
    before = activity.baseline(ruleset["id"]) if activity and ruleset["new_only"] and not redo else {}
    planner = Planner(ruleset, tags, handled=handled, now=now, cancel=cancel)
    for path, info in files:
        if cancel and cancel():
            break
        if before.get(path_key(path)) == born(info):
            result.files.append(FilePlan(path, info.st_size, info.st_mtime_ns, "handled",
                                         "It was here before watching started."))
        else:
            try:
                result.files.append(planner.plan_file(path, info))
            except OcrStopped:
                break
    return result
