"""UniFile -- what duplicate scans found out, kept so nothing has to be read twice.

Two things are in here: what was worked out about each file, which counts as long as the file has the same size,
modified time and file number, and the results of the last scans with their ticks. It's all in one database in the
app data folder. A database that can't be used never stops a scan. It only means that nothing is remembered.
"""
from __future__ import annotations

import logging
import os
import sqlite3
import time
from array import array
from dataclasses import dataclass, field
from typing import Any

from unifile import keep_rules
from unifile.config import _APP_DATA_DIR
from unifile.duplicates import DupInfo, ScanCancelled, mark_folders
from unifile.fileops import path_key
from unifile.folder_compare import contents
from unifile.similar_videos import Video
from unifile.sqlite_policy import connect_sqlite

logger = logging.getLogger(__name__)

_DB_FILE = os.path.join(_APP_DATA_DIR, "duplicate_scans.sqlite3")
_VERSION = 1
_KEEP_SCANS = 10
_FACT_BYTES = 300 << 20  # room for what's known about files, the rest is for results
_MAX_BYTES = 500 << 20
_BATCH = 500
_DAMAGE = (sqlite3.SQLITE_ERROR, sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB)
_READ = {"picture": lambda bits: int(bits, 2), "sound": lambda packed: array("I", packed), "video": Video.unpack}
_TABLES = """
CREATE TABLE facts (path TEXT, kind TEXT, size INTEGER, mtime_ns INTEGER, number TEXT, value, seen INTEGER,
                    PRIMARY KEY (path, kind)) WITHOUT ROWID;
CREATE TABLE scans (id INTEGER PRIMARY KEY AUTOINCREMENT, root TEXT, taken REAL, finished INTEGER, groups INTEGER,
                    files INTEGER);
CREATE TABLE members (scan INTEGER REFERENCES scans ON DELETE CASCADE, path TEXT, place INTEGER, grp INTEGER,
                      kind TEXT, files INTEGER, size INTEGER, mtime_ns INTEGER, pixels INTEGER, bitrate INTEGER,
                      kept INTEGER, ticked INTEGER DEFAULT 0, PRIMARY KEY (scan, path)) WITHOUT ROWID;
"""


def identity(path: str) -> tuple[int, int, str] | None:
    """Return what stays the same as long as a file isn't changed or replaced."""
    try:
        info = os.stat(path)
    except OSError:
        return None
    return info.st_size, info.st_mtime_ns, f"{info.st_dev}-{info.st_ino}" if info.st_ino else ""


def _can_be_saved(path: str) -> bool:
    """Return whether the database takes a path. Windows allows names with half a character in them."""
    try:
        path.encode()
    except UnicodeEncodeError:
        return False
    return True


def _is_whole(kind: str, value: Any) -> bool:
    """Return whether what's stored about a file still makes sense."""
    try:
        if kind in _READ:
            _READ[kind](value)
    except Exception:  # there's no telling what a damaged value leads to
        return False
    return bool(value)


class DuplicateStore:
    """One connection, for the thread that made it. Use it as a context manager."""

    def __init__(self, path: str | None = None):
        self.path = path or _DB_FILE
        self._db: sqlite3.Connection | None = None
        self._new: list[tuple] = []
        self._now = int(time.time())
        self._full = self._restarted = False
        self._connect()

    def _connect(self) -> None:
        for _attempt in range(2):  # the second time starts out clean, after a damaged one was thrown away
            try:
                self._open()
                return
            except (sqlite3.Error, UnicodeDecodeError, RuntimeError, OSError) as exc:
                if not self._give_up(exc):
                    return

    def _open(self) -> None:
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        self._db = connect_sqlite(self.path)
        version = self._db.execute("PRAGMA user_version").fetchone()[0]
        if version == 0:
            self._db.executescript(f"BEGIN; {_TABLES} PRAGMA user_version={_VERSION}; COMMIT;")
        elif version != _VERSION:
            raise sqlite3.DatabaseError(f"made by another version of UniFile ({version})")
        self._db.execute("SELECT 1 FROM facts, scans, members LIMIT 1").fetchone()
        page = self._db.execute("PRAGMA page_size").fetchone()[0]
        self._db.execute(f"PRAGMA max_page_count={_MAX_BYTES // page}")

    def _give_up(self, problem: Exception) -> bool:
        """Go on without the database. Returns True for a damaged one, which is thrown away."""
        logger.warning("Duplicate scans aren't remembered: %s", problem)
        db, self._db = self._db, None
        if db is not None:
            db.close()
        code = getattr(problem, "sqlite_errorcode", None)
        damaged = isinstance(problem, (sqlite3.DatabaseError, UnicodeDecodeError))
        if not damaged or (code is not None and code & 0xff not in _DAMAGE):
            return False
        for name in (self.path, f"{self.path}-wal", f"{self.path}-shm"):
            try:
                os.remove(name)
            except OSError:
                pass
        return True

    def _run(self, work, otherwise: Any = None) -> Any:
        """Do *work* with the database in one transaction. Whatever goes wrong with it ends here."""
        while self._db is not None:
            try:
                with self._db:
                    return work(self._db)
            except (sqlite3.Error, UnicodeDecodeError) as exc:
                if self._give_up(exc) and not self._restarted:
                    self._restarted = True
                    self._connect()
        return otherwise

    def __enter__(self) -> DuplicateStore:
        return self

    def __exit__(self, *_exc: object) -> None:
        self._flush()
        if self._db is not None:
            self._db.close()
            self._db = None

    # What's known about files

    def fact(self, path: str, kind: str, compute) -> Any:
        """Return what *compute* says about a file, or what it said before if the file hasn't changed since."""
        before = identity(path) if _can_be_saved(path) else None
        key = path_key(path)
        known = before and self._run(lambda db: db.execute(
            "SELECT size, mtime_ns, number, value FROM facts WHERE path=? AND kind=?", (key, kind)).fetchone())
        if known and tuple(known[:3]) == before and _is_whole(kind, known[3]):
            value = known[3]
        else:
            value = compute(path)
            if not value or before is None or identity(path) != before:
                return value
        if not self._full:
            self._new.append((key, kind, *before, value, self._now))
            if len(self._new) >= _BATCH:
                self._flush()
        return value

    def _flush(self) -> None:
        rows, self._new = self._new, []

        def write(db):
            if self._used(db) > _FACT_BYTES:
                db.execute("DELETE FROM facts WHERE seen<?", (self._now,))  # what this scan had no use for
                self._full = self._used(db) > _FACT_BYTES
            if not self._full:
                db.executemany("INSERT OR REPLACE INTO facts VALUES (?,?,?,?,?,?,?)", rows)

        if rows:
            self._run(write)

    @staticmethod
    def _used(db) -> int:
        pages, free, size = (db.execute(f"PRAGMA {name}").fetchone()[0]
                             for name in ("page_count", "freelist_count", "page_size"))
        return (pages - free) * size

    # Results

    def save_scan(self, root: str, found: dict[str, DupInfo], *, finished: bool) -> int:
        """Save what a scan found and return its number, or 0 when there's nothing saved.

        A scan that was stopped never takes the place of one that got to the end.
        """
        self._flush()
        if not _can_be_saved(root):
            return 0
        found = {path: info for path, info in found.items() if _can_be_saved(path)}

        def write(db):
            for old, folder, whole in db.execute("SELECT id, root, finished FROM scans").fetchall():
                if path_key(folder) == path_key(root) and (finished or (found and not whole)):
                    db.execute("DELETE FROM scans WHERE id=?", (old,))
            if not found:
                return 0
            number = db.execute(
                "INSERT INTO scans (root, taken, finished, groups, files) VALUES (?,?,?,?,?)",
                (root, time.time(), finished, len({info.group_id for info in found.values()}), len(found))).lastrowid
            db.executemany("INSERT INTO members VALUES (?,?,?,?,?,?,?,?,?,?,?,0)", (
                (number, path, place, info.group_id, info.kind, info.files, *(info.stamp or (-1, -1)), info.pixels,
                 info.bitrate, info.is_original)
                for place, (path, info) in enumerate(found.items())))
            db.execute("DELETE FROM scans WHERE id NOT IN (SELECT id FROM scans ORDER BY id DESC LIMIT ?)",
                       (_KEEP_SCANS,))
            return number

        return self._run(write, 0)

    def scans(self) -> list[tuple[int, str, float, bool, int]]:
        """Return the saved scans, the newest first: number, folder, when, whether it finished, and groups."""
        return self._run(lambda db: db.execute(
            "SELECT id, root, taken, finished, groups FROM scans ORDER BY id DESC").fetchall(), [])

    def save_marks(self, scan: int, marks: dict[str, tuple[bool, bool]]) -> None:
        """Save which files are ticked now, and which ones the ticks were made to keep."""
        if marks:
            self._run(lambda db: db.executemany(
                "UPDATE members SET ticked=?, kept=? WHERE scan=? AND path=?",
                [(*mark, scan, path) for path, mark in marks.items() if _can_be_saved(path)]))

    def open_scan(self, scan: int, rules: list[dict[str, Any]], cancel=lambda: False) -> SavedScan | None:
        """Return a saved scan with every file held against what's on the disk now, or None when that's cancelled."""
        row = self._run(lambda db: db.execute("SELECT root, taken, finished FROM scans WHERE id=?", (scan,)).fetchone())
        if row is None:
            return None
        saved = SavedScan(scan, row[0], row[1], bool(row[2]), os.path.isdir(row[0]))
        members = self._run(lambda db: db.execute(
            "SELECT path, grp, kind, files, size, mtime_ns, pixels, bitrate, kept, ticked FROM members WHERE scan=? "
            "ORDER BY place", (scan,)).fetchall(), [])

        def keep_going():
            if cancel():
                raise ScanCancelled

        try:
            if saved.reachable:
                saved.add(members, rules, keep_going)
        except ScanCancelled:
            return None
        self.save_marks(scan, saved.dropped)
        return saved

    def forget(self) -> bool:
        """Delete everything that's saved."""
        def clear(db):
            for table in ("facts", "members", "scans"):
                db.execute(f"DELETE FROM {table}")
            return True

        self._new.clear()
        return self._run(clear, False) and self._run(lambda db: db.execute("VACUUM") is not None, False)


@dataclass
class SavedScan:
    """A saved scan and what became of its files since."""
    number: int
    root: str
    taken: float
    finished: bool
    reachable: bool
    found: dict[str, DupInfo] = field(default_factory=dict)
    ticked: set[str] = field(default_factory=set)
    gone: int = 0
    changed: int = 0
    dropped: dict[str, tuple[bool, bool]] = field(default_factory=dict)  # new marks where another copy stays now

    def add(self, rows: list[tuple], rules: list[dict[str, Any]], keep_going) -> None:
        now = {}
        for path, _group, kind, *_rest in rows:
            keep_going()
            if kind == "Folder":
                inside = contents(path, keep_going)
                now[path] = inside.identity() if inside.files else None
            else:
                now[path] = identity(path)
        as_scanned = {here[2] or path for path, _group, _kind, _files, size, mtime_ns, *_rest in rows
                      if (here := now[path]) and here[:2] == (size, mtime_ns)}
        names: dict[str, str] = {}  # each file by its number, and the first name it has here
        groups: dict[int, dict[str, DupInfo]] = {}
        kept_then, ticked_then = set(), set()
        for path, group, kind, files, size, mtime_ns, pixels, bitrate, kept, ticked in rows:
            here = now[path]
            if here is None:
                self.gone += 1
                continue
            number = here[2] or path
            first = names.setdefault(number, path)
            changed = number not in as_scanned  # a copy that was linked since is another name for a scanned file
            self.changed += changed
            groups.setdefault(group, {})[path] = DupInfo(
                group_id=group, kind=kind, files=files, stamp=(size, mtime_ns) if changed else here[:2],
                pixels=pixels, bitrate=bitrate, is_perceptual=kind not in ("Exact", "Folder"),
                is_semantic=kind == "Semantic", changed=changed, linked_to="" if first == path else first)
            if kept:
                kept_then.add(path)
            if ticked and not changed:
                ticked_then.add(path)
        listed = [members for members in groups.values() if len(members) > 1]
        for members in listed:
            self.found.update(members)
        mark_folders(self.found)
        for members in listed:
            keep_rules.settle(list(members.items()), rules)
            if any(info.is_original and path in kept_then for path, info in members.items()):
                self.ticked |= ticked_then & members.keys()
            else:
                self.dropped.update((path, (False, info.is_original)) for path, info in members.items())
