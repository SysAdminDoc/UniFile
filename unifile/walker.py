"""UniFile -- the one way every scan lists files, and what no scan picks up."""
from __future__ import annotations

import os
import re
import stat
import time
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field

from unifile.cloud_storage import is_cloud_only
from unifile.config import is_protected, is_protected_itself, load_allowed_projects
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
_UNINSTALLER = re.compile(r"unins\d{3}|uninst(all(er)?)?([ _-].*)?")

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


def find_project(names: Iterable[str]) -> Project | None:
    """Tell from the names in a folder whether it's a project, an app or a game."""
    lowered = {name.lower(): name for name in names}
    for low, name in lowered.items():
        stem, ext = os.path.splitext(low)
        if ext == ".exe" and _UNINSTALLER.fullmatch(stem):
            return Project(f"Installed app ({name})", installed=True)
    for low, name in lowered.items():
        label = _PROJECT_NAMES.get(low) or _PROJECT_ENDINGS.get(os.path.splitext(low)[1])
        if label:
            return Project(f"{label} ({name})")
    if {"assets", "projectsettings"} <= lowered.keys():
        return Project("Unity project (ProjectSettings)")
    if {".exe", ".dll"} <= {os.path.splitext(low)[1] for low in lowered}:
        return Project("App (a program with its DLL files)")
    return None


def project_at(path: str) -> Project | None:
    """Like :func:`find_project`, for a folder on disk. One the user allowed isn't a project."""
    if path_key(path) in {path_key(allowed) for allowed in load_allowed_projects()}:
        return None
    try:
        return find_project(os.listdir(path))
    except OSError:
        return None


def describe(counts: Mapping[str, int]) -> str:
    """Say it in one line, such as "2 cloud only, 1 protected". Empty when nothing was left alone."""
    return ", ".join(f"{counts[reason]:,} {labels[counts[reason] != 1]}"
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
        return {"counts": {reason: self.counts[reason] for reason in LABELS if self.counts[reason]},
                "items": [{"path": item.path, "reason": item.reason, "detail": item.detail}
                          for item in self.items[:limit]]}


@dataclass(frozen=True)
class Found:
    """A file to work with. Opening one that is ``cloud`` would download it."""
    path: str
    info: os.stat_result
    cloud: bool = False

    @property
    def name(self) -> str:
        return os.path.basename(self.path)


@dataclass
class Folder:
    path: str
    depth: int  # 0 is the folder the scan started in
    files: list[Found] = field(default_factory=list)
    folders: list[str] = field(default_factory=list)
    whole: bool = True  # False when something in it was left alone


class Walk:
    """List the files under *root* that a scan may use, then say in ``skipped`` what it left alone.

    Links and mounted folders, protected and ignored paths, unfinished downloads, files that are
    only in the cloud and whole projects or apps are never picked up. The folder the scan starts in
    was picked by the user, so it's always read, even when it's a project or protected itself.

    ``hidden`` includes hidden files. ``clutter`` includes unfinished downloads nobody touched for
    an hour. ``cloud`` includes files that are only in the cloud, marked as such.
    ``leave(path, name, is_folder)`` returns a further reason to leave something alone.
    """

    def __init__(self, root: str | os.PathLike[str], *, depth: int | None = None, hidden: bool = False,
                 clutter: bool = False, cloud: bool = False, ignore: IgnoreFilter | None = None,
                 leave: Callable[[str, str, bool], str | None] | None = None,
                 protected: Callable[[str], bool] = is_protected, cancel: Callable[[], bool] | None = None,
                 skipped: Skipped | None = None):
        self.root = os.path.normpath(os.fspath(root))
        self.skipped = Skipped() if skipped is None else skipped
        self._depth = depth
        self._hidden, self._clutter, self._cloud = hidden, clutter, cloud
        self._ignore = ignore if ignore is not None else IgnoreFilter.from_directory(self.root)
        self._leave = leave
        # Everything in a protected folder counts as protected. Whoever starts there wants to see what's
        # inside, so only what is protected in its own right stays out.
        self._protected = is_protected_itself if protected(self.root) else protected
        self._cancel = cancel
        self._allowed = {path_key(path) for path in load_allowed_projects()}

    def __iter__(self) -> Iterator[Found]:
        for folder in self.folders():
            yield from folder.files

    def folders(self) -> Iterator[Folder]:
        """Yield each folder before the ones inside it. Raises OSError when the first can't be read."""
        pending = [(self.root, 0)]
        while pending:
            path, depth = pending.pop()
            try:
                with os.scandir(path) as listing:
                    entries = sorted(listing, key=lambda entry: entry.name.casefold())
            except OSError as exc:
                if path == self.root:
                    raise
                self.skipped.add(path, "unreadable", exc.strerror or "")
                continue
            if depth and path_key(path) not in self._allowed:
                project = find_project(entry.name for entry in entries)
                if project:
                    self.skipped.add(path, "project", project.why)
                    continue
            folder = Folder(path, depth)
            downloads = [entry.name.lower() for entry in entries if entry.name.lower().endswith(".part")]
            for entry in entries:
                if self._cancel and self._cancel():
                    return
                if entry.name == _OWN_FOLDER:
                    folder.whole = False
                    continue
                self._sort_out(entry, folder, downloads)
            yield folder
            if self._depth is None or depth < self._depth:
                pending.extend((inside, depth + 1) for inside in reversed(folder.folders))

    def _sort_out(self, entry: os.DirEntry, folder: Folder, downloads: list[str]) -> None:
        path = os.path.join(folder.path, entry.name)
        try:
            listed = entry.stat(follow_symlinks=False)
            is_folder = stat.S_ISDIR(listed.st_mode)
            cloud = is_cloud_only(entry.name, getattr(listed, "st_file_attributes", 0), is_folder)
            reason = self._reason(path, entry.name, listed, is_folder)
            if reason is None and cloud and (is_folder or not self._cloud):
                reason = "cloud"
            if reason is None and is_folder:
                folder.folders.append(path)
                return
            if reason is None:
                # A listing can be behind for a file with a second name or one being written. For a file
                # that's only in the cloud it's all there is to go by.
                info = listed if cloud else os.lstat(path)
                if self._unfinished(entry.name, info, downloads):
                    reason = "unfinished"
                else:
                    reason = self._leave(path, entry.name, False) if self._leave else None
                if reason is None:
                    folder.files.append(Found(path, info, cloud))
                    self.skipped.cloud_only += cloud
                    return
        except FileNotFoundError:
            return  # gone since the folder was listed
        except OSError as exc:
            self.skipped.add(path, "unreadable", exc.strerror or "")
            folder.whole = False
            return
        self.skipped.add(path, reason)
        folder.whole = False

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


def is_hidden(name: str, info: os.stat_result, is_folder: bool = False) -> bool:
    attributes = getattr(info, "st_file_attributes", 0)
    return (name.startswith(".") or is_folder and name.startswith("$")
            or bool(attributes & (stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM)))
