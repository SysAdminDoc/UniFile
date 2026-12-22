"""UniFile -- folder rules: decide what would happen to every file, without touching one."""
from __future__ import annotations

import os
import stat
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from unifile.cloud_storage import is_placeholder_file
from unifile.config import is_protected
from unifile.folder_rules.activity import Activity, born, path_key
from unifile.folder_rules.conditions import rule_matches
from unifile.folder_rules.facts import FileFacts, is_hidden, split_name
from unifile.folder_rules.fileops import TEMP_SUFFIX, split_arguments
from unifile.folder_rules.model import Problem, folder_problem, rule_fingerprint, set_problems, tag_problems
from unifile.folder_rules.tokens import Expander, MissingValue, fill_counter, has_counter
from unifile.ignore import IgnoreFilter

PARTIAL_EXTS = {"crdownload", "part", "partial", "download", "opdownload", "!ut", "aria2", "bc!"}
TEMP_EXTS = {"tmp", "temp"}  # browsers start downloads with these, but old ones are only clutter
TEMP_SECONDS = 3600
MAX_PATH = 259
_CONTENT_FIELDS = {"content", "taken", "artist", "album", "title", "genre", "camera", "author", "width", "height",
                   "duration", "pages"}
_LINK_TAGS = {getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003),
              getattr(stat, "IO_REPARSE_TAG_SYMLINK", 0xA000000C)}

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


@dataclass
class FilePlan:
    """The outcome for one file: ready, handled, nothing, ignored, blocked or busy."""
    path: str
    size: int
    mtime: int
    status: str = "nothing"
    message: str = ""
    steps: list[Step] = field(default_factory=list)
    rules: list[str] = field(default_factory=list)
    rule_keys: list[str] = field(default_factory=list)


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


def _is_link(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or getattr(info, "st_reparse_tag", 0) in _LINK_TAGS


def _is_unfinished(name: str, info: os.stat_result) -> bool:
    ext = split_name(name)[1].lower()
    return (ext in PARTIAL_EXTS or name.startswith("~$") or name.endswith(TEMP_SUFFIX)
            or ext in TEMP_EXTS and time.time() - info.st_mtime < TEMP_SECONDS)


def scan_files(ruleset: dict[str, Any], *, other_roots: Iterable[str] = (),
               cancel: Callable[[], bool] | None = None) -> list[FileEntry]:
    """List the files a rule set may touch.

    Hidden, system, protected and online-only files are left out, along with links,
    unfinished downloads, code checkouts and folders that have their own rules.
    """
    root = os.path.normpath(ruleset["folder"])
    ignored = IgnoreFilter.from_directory(root)
    for pattern in ruleset["skip"]:
        ignored.add_pattern(pattern)
    own_rules = {path_key(path) for path in other_roots} - {path_key(root)}
    found: list[FileEntry] = []
    pending = [root]
    while pending:
        folder = pending.pop()
        try:
            names = sorted(os.listdir(folder), key=str.casefold)
        except OSError:
            if folder == root:
                raise
            continue
        subfolders = []
        for name in names:
            if cancel and cancel():
                return found
            path = os.path.join(folder, name)
            try:
                info = os.lstat(path)
            except OSError:
                continue
            is_dir = stat.S_ISDIR(info.st_mode)
            if (_is_link(info) or is_hidden(name, info) or is_protected(path)
                    or ignored.is_ignored(os.path.relpath(path, root), is_dir)):
                continue
            if is_dir:
                if (ruleset["subfolders"] and path_key(path) not in own_rules
                        and not os.path.lexists(os.path.join(path, ".git"))):
                    subfolders.append(path)
            elif stat.S_ISREG(info.st_mode) and not _is_unfinished(name, info) and not is_placeholder_file(path):
                found.append((path, info))
        pending.extend(reversed(subfolders))
    return found


class Planner:
    """Work out every step for the files of one rule set."""

    def __init__(self, ruleset: dict[str, Any], tags: list[dict[str, str]], *,
                 handled: dict[str, set[tuple[str, int, int]]] | None = None, now: datetime | None = None):
        from unifile.cli_scan import _effective_categories
        from unifile.files import _build_ext_map

        self.ruleset = ruleset
        self.root = os.path.normpath(ruleset["folder"])
        self.handled = handled or {}
        self.now = now or datetime.now()
        self.categories = _effective_categories(Path(self.root))
        self._ext_map = _build_ext_map(self.categories)
        self.expander = Expander(tags, self.category, self.now)
        self.rules = [(rule, rule_fingerprint(rule)) for rule in ruleset["rules"] if rule["enabled"]]
        self._reads_content = any(row["field"] in _CONTENT_FIELDS
                                  for rule, _key in self.rules for row in rule["conditions"] + rule["except"])
        self._reserved: set[str] = set()

    def category(self, facts: FileFacts) -> str:
        return self._ext_map.get(facts.ext, "Other")

    def category_folder(self, facts: FileFacts, where: str) -> str:
        from unifile.cli_scan import _destination_for_category
        root = None if where == "library" else Path(self.root)
        return os.path.normpath(_destination_for_category(self.category(facts), self.categories, Path(self.root), root))

    def plan_file(self, path: str, info: os.stat_result) -> FilePlan:
        plan = FilePlan(path, info.st_size, info.st_mtime_ns)
        if self._reads_content:
            try:
                with open(path, "rb") as handle:
                    handle.read(1)
            except OSError:
                # An unreadable file would look empty and could match "doesn't contain".
                plan.status, plan.message = "busy", "The file can't be read right now."
                return plan
        reserved_before = set(self._reserved)
        try:
            _FileWalk(self, plan, FileFacts(path, self.root, info)).walk()
        except (_Blocked, MissingValue) as exc:
            plan.status, plan.message, plan.steps = "blocked", str(exc), []
            self._reserved = reserved_before
        return plan

    # Choosing a free destination -------------------------------------------
    def _free(self, path: str) -> bool:
        return path_key(path) not in self._reserved and not os.path.lexists(path)

    def _check_destination(self, path: str) -> None:
        if is_protected(path):
            raise _Blocked("The destination is a protected system location.")
        drive = os.path.splitdrive(path)[0]
        if drive and not os.path.exists(drive + os.sep):
            raise _Blocked(f"{drive} isn't available right now.")
        if os.name == "nt" and len(path) > MAX_PATH:
            raise _Blocked("The new path would be longer than Windows allows.")

    def place(self, folder: str, name: str, clash: str, current: str) -> tuple[str, bool]:
        """Return the destination and whether the file there gets replaced."""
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
            if not rule_matches(rule, self.facts, self.planner.now):
                continue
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

    def _copy(self, folder: str, clash: str) -> None:
        if path_key(folder) == path_key(self.facts.folder):
            return  # a copy next to the original would be copied again, forever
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
                now: datetime | None = None, cancel: Callable[[], bool] | None = None) -> FolderPlan:
    """Plan a whole folder. A folder with a broken rule gets problems and no steps.

    Skipping only the broken rule would let its files fall through to a later rule,
    which could be the one that recycles things.
    """
    active = {**ruleset, "rules": [rule for rule in ruleset["rules"] if rule["enabled"]]}
    result = FolderPlan(ruleset, problems=set_problems(active, tags) + tag_problems(tags))
    if folder_problem(ruleset["folder"]):
        return result
    if files is None:
        files = scan_files(ruleset, other_roots=other_roots, cancel=cancel)
    if result.problems:
        return result
    handled = activity.handled(ruleset["id"]) if activity and not redo else {}
    before = activity.baseline(ruleset["id"]) if activity and ruleset["new_only"] and not redo else {}
    planner = Planner(ruleset, tags, handled=handled, now=now)
    for path, info in files:
        if cancel and cancel():
            break
        if before.get(path_key(path)) == born(info):
            result.files.append(FilePlan(path, info.st_size, info.st_mtime_ns, "handled",
                                         "It was here before watching started."))
        else:
            result.files.append(planner.plan_file(path, info))
    return result
