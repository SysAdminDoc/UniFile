"""UniFile -- folder rules: the activity log, what was already handled, and saved layouts.

The shared undo stack only knows how to move files back and keeps 50 batches.
Rules also copy, recycle and run programs, so they keep their own history here.
"""
from __future__ import annotations

import csv
import json
import os
import threading
import time
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from typing import Any

from unifile.config import _APP_DATA_DIR
from unifile.folder_rules.facts import birth_time
from unifile.sqlite_policy import connect_sqlite

ACTIVITY_FILE = os.path.join(_APP_DATA_DIR, "folder_rules.sqlite")
KEEP_DAYS = 180
HOP_WINDOW = 600
_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY, started REAL NOT NULL, set_id TEXT NOT NULL, set_name TEXT NOT NULL,
    folder TEXT NOT NULL, trigger TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS steps (
    id INTEGER PRIMARY KEY, run_id INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    at REAL NOT NULL, origin TEXT NOT NULL, rule TEXT NOT NULL, rule_key TEXT NOT NULL, op TEXT NOT NULL,
    src TEXT NOT NULL, dst TEXT NOT NULL, status TEXT NOT NULL, message TEXT NOT NULL DEFAULT '',
    size INTEGER NOT NULL DEFAULT 0, mtime INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS steps_run ON steps(run_id);
CREATE TABLE IF NOT EXISTS handled (
    set_id TEXT NOT NULL, path TEXT NOT NULL, rule_key TEXT NOT NULL,
    size INTEGER NOT NULL, mtime INTEGER NOT NULL, at REAL NOT NULL,
    PRIMARY KEY (set_id, path, rule_key));
CREATE TABLE IF NOT EXISTS hops (path TEXT PRIMARY KEY, count INTEGER NOT NULL, at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS baselines (set_id TEXT PRIMARY KEY, folder TEXT NOT NULL, at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS baseline_files (
    set_id TEXT NOT NULL, path TEXT NOT NULL, born INTEGER NOT NULL, PRIMARY KEY (set_id, path));
CREATE TABLE IF NOT EXISTS layouts (
    id INTEGER PRIMARY KEY, at REAL NOT NULL, set_id TEXT NOT NULL, folder TEXT NOT NULL,
    last_step INTEGER NOT NULL, files TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS waiting (
    set_id TEXT NOT NULL, drive TEXT NOT NULL, files INTEGER NOT NULL, PRIMARY KEY (set_id, drive));
CREATE TABLE IF NOT EXISTS held (
    set_id TEXT PRIMARY KEY, at REAL NOT NULL, rules TEXT NOT NULL, run TEXT NOT NULL);
"""
STEP_COLUMNS = ("id", "run_id", "at", "origin", "rule", "rule_key", "op", "src", "dst", "status",
                "message", "size", "mtime", "set_name", "trigger")


def path_key(path: str) -> str:
    return os.path.normcase(os.path.normpath(path))


def born(info: os.stat_result) -> int:
    return int(birth_time(info) * 1000)


class Activity:
    """SQLite history shared by the window, the background watcher and the command line."""

    def __init__(self, path: str | None = None):
        self.path = path or ACTIVITY_FILE
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        self._lock = threading.RLock()
        self._held_at = 0.0
        self._db = connect_sqlite(self.path, check_same_thread=False)
        with self._write() as db:
            for statement in _SCHEMA.split(";\n"):
                if statement.strip():
                    db.execute(statement)

    def close(self) -> None:
        with self._lock:
            self._db.close()

    @contextmanager
    def _write(self) -> Iterator[Any]:
        with self._lock, self._db:
            yield self._db

    def _read(self, query: str, values: Iterable[Any] = ()) -> list[tuple]:
        with self._lock:
            return [tuple(row) for row in self._db.execute(query, tuple(values)).fetchall()]

    # Runs and steps -------------------------------------------------------
    def begin_run(self, ruleset: dict[str, Any], trigger: str) -> int:
        with self._write() as db:
            return db.execute(
                "INSERT INTO runs (started, set_id, set_name, folder, trigger) VALUES (?, ?, ?, ?, ?)",
                (time.time(), ruleset["id"], ruleset["name"], ruleset["folder"], trigger)).lastrowid

    def add_step(self, run_id: int, *, origin: str, rule: str, rule_key: str, op: str, src: str, dst: str = "",
                 status: str = "started", message: str = "", size: int = 0, mtime: int = 0) -> int:
        with self._write() as db:
            return db.execute(
                "INSERT INTO steps (run_id, at, origin, rule, rule_key, op, src, dst, status, message, size, mtime)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (run_id, time.time(), origin, rule, rule_key, op, src, dst, status, message, size, mtime)).lastrowid

    def finish_step(self, step_id: int, status: str, message: str = "") -> None:
        with self._write() as db:
            db.execute("UPDATE steps SET status = ?, message = ? WHERE id = ?", (status, message, step_id))

    def made(self, step_id: int, size: int, mtime: int) -> None:
        """Note what a step's own file looks like, so undo can tell whether it was changed since."""
        with self._write() as db:
            db.execute("UPDATE steps SET size = ?, mtime = ? WHERE id = ?", (size, mtime, step_id))

    def drop_step(self, step_id: int) -> None:
        with self._write() as db:
            db.execute("DELETE FROM steps WHERE id = ?", (step_id,))

    def drop_empty_run(self, run_id: int) -> None:
        with self._write() as db:
            db.execute("DELETE FROM runs WHERE id = ? AND NOT EXISTS "
                       "(SELECT 1 FROM steps WHERE run_id = runs.id)", (run_id,))

    def steps(self, *, search: str = "", run_id: int | None = None, limit: int = 1000) -> list[dict[str, Any]]:
        """Return steps, newest first."""
        where, values = ["steps.op NOT IN ('mkdir', 'unpack')"] if run_id is None else ["steps.run_id = ?"], []
        if run_id is not None:
            values.append(run_id)
        for word in search.split():
            escaped = word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            where.append("(src || ' ' || dst || ' ' || rule || ' ' || op || ' ' || steps.status || ' ' || message"
                         " || ' ' || set_name) LIKE ? ESCAPE '\\'")
            values.append(f"%{escaped}%")
        rows = self._read(
            f"SELECT {', '.join('steps.' + name for name in STEP_COLUMNS[:13])}, set_name, trigger FROM steps "
            f"JOIN runs ON runs.id = steps.run_id WHERE {' AND '.join(where)} ORDER BY steps.id DESC LIMIT ?",
            (*values, limit))
        return [dict(zip(STEP_COLUMNS, row, strict=True)) for row in rows]

    def last_undoable_run(self) -> int | None:
        rows = self._read("SELECT MAX(run_id) FROM steps WHERE status IN ('done', 'started') "
                          "AND op IN ('move', 'copy', 'shortcut', 'compress', 'extract')")
        return rows[0][0]

    def run_info(self, run_id: int) -> dict[str, Any] | None:
        rows = self._read("SELECT id, started, set_id, set_name, folder, trigger FROM runs WHERE id = ?", (run_id,))
        return dict(zip(("id", "started", "set_id", "set_name", "folder", "trigger"), rows[0], strict=True)) \
            if rows else None

    def export_csv(self, path: str, search: str = "") -> int:
        rows = self.steps(search=search, limit=1_000_000)
        with open(path, "w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["Time", "Folder", "Started by", "Rule", "Action", "From", "To", "Result", "Details"])
            for row in rows:
                cells = [time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(row["at"])), row["set_name"],
                         row["trigger"], row["rule"], row["op"], row["src"], row["dst"], row["status"], row["message"]]
                # A leading = + - or @ would be run as a formula by a spreadsheet.
                writer.writerow([f"'{cell}" if cell[:1] in tuple("=+-@\t\r") else cell for cell in cells])
        return len(rows)

    def clear(self) -> None:
        """Empty the log. What was already handled is kept, so nothing gets sorted twice."""
        with self._write() as db:
            db.execute("DELETE FROM steps")
            db.execute("DELETE FROM runs")

    def prune(self) -> None:
        limit = time.time() - KEEP_DAYS * 86400
        with self._write() as db:
            db.execute("DELETE FROM steps WHERE at < ?", (limit,))
            db.execute("DELETE FROM runs WHERE started < ? AND NOT EXISTS "
                       "(SELECT 1 FROM steps WHERE run_id = runs.id)", (limit,))
            db.execute("DELETE FROM hops WHERE at < ?", (time.time() - HOP_WINDOW,))
            old = db.execute("SELECT DISTINCT path FROM handled WHERE at < ?", (limit,)).fetchall()
            gone = [(row[0],) for row in old if os.path.isdir(os.path.dirname(row[0])) and not os.path.lexists(row[0])]
            db.executemany("DELETE FROM handled WHERE path = ?", gone)

    # Already handled ------------------------------------------------------
    def handled(self, set_id: str) -> dict[str, set[tuple[str, int, int]]]:
        result: dict[str, set[tuple[str, int, int]]] = {}
        for path, key, size, mtime in self._read(
                "SELECT path, rule_key, size, mtime FROM handled WHERE set_id = ?", (set_id,)):
            result.setdefault(path, set()).add((key, size, mtime))
        return result

    def mark_handled(self, set_id: str, path: str, rule_keys: Iterable[str], size: int, mtime: int) -> None:
        with self._write() as db:
            db.executemany("INSERT OR REPLACE INTO handled VALUES (?, ?, ?, ?, ?, ?)",
                           [(set_id, path_key(path), key, size, mtime, time.time()) for key in rule_keys])

    # Files that wait for a drive or for an answer --------------------------
    def set_waiting(self, set_id: str, drives: dict[str, int]) -> None:
        """Remember how many files of a folder wait for each drive that's away."""
        with self._write() as db:
            db.execute("DELETE FROM waiting WHERE set_id = ?", (set_id,))
            db.executemany("INSERT INTO waiting VALUES (?, ?, ?)",
                           [(set_id, drive, files) for drive, files in drives.items()])

    def waiting(self) -> list[tuple[str, str, int]]:
        """Return (set id, drive, number of files) for every drive files wait for."""
        return self._read("SELECT set_id, drive, files FROM waiting ORDER BY drive, set_id")

    def hold(self, set_id: str, rules: str, run: dict[str, Any]) -> None:
        """Keep a run that needs an answer. It replaces an older one for the same folder."""
        with self._write() as db:
            # The time tells two holds apart, and Windows can give the same one twice in a row.
            self._held_at = max(time.time(), self._held_at + 0.001)
            db.execute("INSERT OR REPLACE INTO held VALUES (?, ?, ?, ?)", (set_id, self._held_at, rules, json.dumps(run)))

    def held_state(self, set_id: str) -> tuple[float, str] | None:
        """Return when a folder's held run was planned and by which rules."""
        rows = self._read("SELECT at, rules FROM held WHERE set_id = ?", (set_id,))
        return rows[0] if rows else None

    def held(self) -> list[tuple[str, float, dict[str, Any]]]:
        """Return (set id, when it was planned, the run) for every held run, oldest first."""
        return [(set_id, at, json.loads(run))
                for set_id, at, run in self._read("SELECT set_id, at, run FROM held ORDER BY at")]

    def drop_held(self, set_id: str, at: float | None = None) -> bool:
        """Forget a held run and return whether it was there. *at* picks one exact plan."""
        with self._write() as db:
            return db.execute("DELETE FROM held WHERE set_id = ? AND at = COALESCE(?, at)", (set_id, at)).rowcount > 0

    def forget_waits(self, keep: Iterable[str]) -> None:
        """Drop what waits in folders other than *keep*, because nothing watches them any more."""
        kept = set(keep)
        for table in ("waiting", "held"):
            for (set_id,) in self._read(f"SELECT DISTINCT set_id FROM {table}"):
                if set_id not in kept:
                    with self._write() as db:
                        db.execute(f"DELETE FROM {table} WHERE set_id = ?", (set_id,))

    # Loop protection ------------------------------------------------------
    def hops(self, path: str) -> int:
        rows = self._read("SELECT count FROM hops WHERE path = ? AND at > ?",
                          (path_key(path), time.time() - HOP_WINDOW))
        return rows[0][0] if rows else 0

    def add_hop(self, src: str, dst: str) -> None:
        count = self.hops(src) + 1
        with self._write() as db:
            db.execute("INSERT OR REPLACE INTO hops VALUES (?, ?, ?)", (path_key(dst), count, time.time()))

    # Files that were there before watching started ------------------------
    @staticmethod
    def _scope(ruleset: dict[str, Any]) -> str:
        # Switching subfolders on brings in files the old baseline never saw.
        return path_key(ruleset["folder"]) + ("|subfolders" if ruleset["subfolders"] else "")

    def has_baseline(self, ruleset: dict[str, Any]) -> bool:
        return bool(self._read("SELECT 1 FROM baselines WHERE set_id = ? AND folder = ?",
                               (ruleset["id"], self._scope(ruleset))))

    def set_baseline(self, ruleset: dict[str, Any], files: Iterable[tuple[str, os.stat_result]]) -> None:
        set_id = ruleset["id"]
        rows = [(set_id, path_key(path), born(info)) for path, info in files]
        with self._write() as db:
            self._drop_baseline(db, set_id)
            db.executemany("INSERT INTO baseline_files VALUES (?, ?, ?)", rows)
            db.execute("INSERT INTO baselines VALUES (?, ?, ?)", (set_id, self._scope(ruleset), time.time()))

    def clear_baseline(self, set_id: str) -> None:
        with self._write() as db:
            self._drop_baseline(db, set_id)

    @staticmethod
    def _drop_baseline(db: Any, set_id: str) -> None:
        db.execute("DELETE FROM baseline_files WHERE set_id = ?", (set_id,))
        db.execute("DELETE FROM baselines WHERE set_id = ?", (set_id,))

    def baseline(self, set_id: str) -> dict[str, int]:
        return dict(self._read("SELECT path, born FROM baseline_files WHERE set_id = ?", (set_id,)))

    # Saved layouts --------------------------------------------------------
    def add_layout(self, set_id: str, folder: str, files: list[list[Any]]) -> int:
        with self._write() as db:
            last = db.execute("SELECT COALESCE(MAX(id), 0) FROM steps").fetchone()[0]
            return db.execute("INSERT INTO layouts (at, set_id, folder, last_step, files) VALUES (?, ?, ?, ?, ?)",
                              (time.time(), set_id, folder, last, json.dumps(files))).lastrowid

    def layouts(self, set_id: str) -> list[dict[str, Any]]:
        rows = self._read("SELECT id, at, folder, last_step, files FROM layouts WHERE set_id = ? ORDER BY id DESC",
                          (set_id,))
        return [{"id": r[0], "at": r[1], "folder": r[2], "last_step": r[3], "files": json.loads(r[4])} for r in rows]

    def drop_layout(self, layout_id: int) -> None:
        with self._write() as db:
            db.execute("DELETE FROM layouts WHERE id = ?", (layout_id,))

    def moves_after(self, step_id: int) -> list[tuple[str, str]]:
        return self._read("SELECT src, dst FROM steps WHERE id > ? AND op = 'move' AND status IN ('done', 'started') "
                          "ORDER BY id", (step_id,))
