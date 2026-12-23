"""UniFile -- moves that can be undone.

Every change is written to the undo history before it happens, so a crash never
leaves a move without a trace. ``Journal`` makes the changes, ``undo_entries``
takes them back, and ``recover`` works out what an interrupted run really did.

Kinds of entries: ``move`` and ``rename`` (``src`` is where the item is now, ``dst``
where it was), ``duplicate`` (``dst`` was removed because ``src`` holds the same
bytes), ``hardlink`` (``dst`` became another name for ``src``), ``recycle`` (``dst`` is
in the Recycle Bin), ``convert`` (``src`` was made from ``dst``, which is in the Recycle
Bin), ``write`` (``src`` is a small file UniFile wrote next to a file it moved, with what
it held before), and ``mkdir`` and ``rmdir`` for folders made and removed along the way.
"""
from __future__ import annotations

import base64
import errno
import json
import os
import re
import shutil
import sqlite3
import stat
import uuid
import zlib
from collections.abc import Callable, Container, Sequence
from dataclasses import dataclass
from datetime import datetime
from itertools import count
from typing import Any

from unifile import companions, fileops
from unifile.fileops import (
    NameTaken,
    OtherDrive,
    ProcessLock,
    StepError,
    free_name,
    is_folder,
    is_link,
    path_key,
)

RUNNING = "running"
_Seen = tuple[tuple[int, int], tuple[int, int]]  # the stamps of two files
_HOUSEKEEPING = {"mkdir", "rmdir"}
_UNCOUNTED = {*_HOUSEKEEPING, "write"}  # what comes along with the files someone moved
_LARGEST_KEPT = 4 * 1024 * 1024  # bytes of a replaced file that go into the history
_TEMP_COPY = re.compile(r"~[0-9a-f]{12}" + re.escape(fileops.TEMP_SUFFIX))
_NOT_WRITTEN = "The undo history couldn't be written, so nothing was changed."


@dataclass
class Merged:
    """What happened when one folder was merged into another."""
    moved: int = 0
    renamed: int = 0
    identical: int = 0

    def summary(self) -> str:
        parts = [f"{self.moved} moved"]
        if self.renamed:
            parts.append(f"{self.renamed} kept under a new name")
        if self.identical:
            parts.append(f"{self.identical} already there")
        return ", ".join(parts)


def _dump(operation: dict) -> str:
    return json.dumps(operation, default=str, separators=(",", ":"))


class Journal:
    """One undoable run. Use it as a context manager in the thread that does the work.

    Nothing is written until the first change. A run that ends without changes leaves no trace.
    """

    def __init__(self, mode: str, source_dir: str = "", **meta: Any):
        self.mode, self.source_dir = mode, source_dir
        self.batch_id: int | None = None
        self._meta = meta
        self._conn: sqlite3.Connection | None = None
        self._lock: ProcessLock | None = None
        self._entries: list[dict[str, Any]] = []
        self._finished: list[int] = []
        self._position = 0
        self._tidied: set[str] = set()
        self.keep_going: Callable[[], None] = lambda: None  # may raise to end a move that goes file by file

    def __enter__(self) -> Journal:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    @property
    def ops(self) -> list[dict[str, Any]]:
        """The changes made so far, without the folders and small files that came along."""
        return [entry["operation"] for entry in self._entries
                if entry["operation"]["type"] not in _UNCOUNTED]

    # Writing the history ---------------------------------------------------

    def _open(self) -> sqlite3.Connection:
        if self._conn is not None:
            return self._conn
        from unifile.cache import _open_operation_log, _operation_log_path
        conn = _open_operation_log()
        if conn is None:
            raise StepError(_NOT_WRITTEN)
        log_path = _operation_log_path()
        lock_name = f"{os.path.basename(log_path)}.run-{uuid.uuid4().hex[:12]}"
        lock = ProcessLock(os.path.join(os.path.dirname(log_path), lock_name))
        try:
            lock.acquire()
            conn.execute("PRAGMA synchronous=FULL")  # a power cut must not lose the record of a move
            self.batch_id = conn.execute(
                "INSERT INTO operation_batches (timestamp, source_dir, mode, status, count, metadata_json) "
                "VALUES (?, ?, ?, ?, 0, ?)",
                (datetime.now().isoformat(), self.source_dir, self.mode, RUNNING,
                 _dump({**self._meta, "lock": lock_name}))).lastrowid
            conn.commit()
        except (OSError, sqlite3.Error) as exc:
            conn.close()
            lock.release(remove=True)
            raise StepError(_NOT_WRITTEN) from exc
        self._conn, self._lock = conn, lock
        self._entries, self._finished, self._position = [], [], 0
        return conn

    def _write_finished(self, conn: sqlite3.Connection) -> None:
        conn.executemany("UPDATE operation_entries SET status='applied' WHERE entry_id=? AND status='started'",
                         [(entry_id,) for entry_id in self._finished])

    def _begin(self, operation: dict[str, Any], entry: dict[str, Any] | None = None) -> dict[str, Any]:
        """Record what is about to happen. Finished steps are saved in the same write."""
        conn = self._open()
        try:
            self._write_finished(conn)
            if entry is None:
                entry_id = conn.execute(
                    "INSERT INTO operation_entries (batch_id, position, operation_json, status, created_at) "
                    "VALUES (?, ?, ?, 'started', ?)",
                    (self.batch_id, self._position, _dump(operation), datetime.now().isoformat())).lastrowid
                entry = {"entry_id": entry_id, "operation": operation}
                self._position += 1
            else:
                conn.execute("UPDATE operation_entries SET operation_json=?, status='started' WHERE entry_id=?",
                             (_dump(operation), entry["entry_id"]))
            conn.commit()
        except sqlite3.Error as exc:
            conn.rollback()
            raise StepError(_NOT_WRITTEN) from exc
        self._finished.clear()
        return entry

    def _done(self, entry: dict[str, Any]) -> None:
        self._finished.append(entry["entry_id"])
        self._entries.append(entry)

    def _drop(self, entry: dict[str, Any]) -> None:
        """Forget a step that didn't happen."""
        assert self._conn is not None
        try:
            self._conn.execute("DELETE FROM operation_entries WHERE entry_id=?", (entry["entry_id"],))
            self._conn.commit()
        except sqlite3.Error:
            self._conn.rollback()  # it stays "started", and recover() will see that nothing moved

    def _describe(self, src: str, target: str, kind: str, info: dict[str, Any]) -> dict[str, Any]:
        operation = {"type": kind, "src": target, "dst": src, "timestamp": datetime.now().isoformat(),
                     "category": "", "confidence": "", "status": "Done", **info}
        try:
            if is_folder(src):
                operation.update(folder=True, id=fileops.identity(src))
            else:
                info = os.lstat(src)
                operation.update(size=info.st_size, mtime_ns=info.st_mtime_ns)
        except OSError as exc:
            fileops._raise_readable(exc, src)
        return operation

    # Changes ---------------------------------------------------------------

    def make_folders(self, path: str) -> None:
        missing: list[str] = []
        while path and not os.path.isdir(path):
            missing.append(path)
            parent = os.path.dirname(path)
            if parent == path:
                break
            path = parent
        for folder in reversed(missing):
            entry = self._begin({"type": "mkdir", "src": folder, "dst": ""})
            try:
                os.mkdir(folder)
            except FileExistsError:
                self._drop(entry)
                if not os.path.isdir(folder):
                    raise StepError(f"Couldn't create the folder {folder}: a file has that name.") from None
            except OSError as exc:
                self._drop(entry)
                raise StepError(f"Couldn't create the folder {folder}: {exc.strerror or exc}") from exc
            else:
                self._done(entry)

    def move(self, src: str, dst: str, *, kind: str = "move", exact: bool = False, **info: Any) -> str:
        """Move a file or folder and return where it went.

        A taken name gets a number added, or raises NameTaken with ``exact``.
        """
        src, dst = os.path.abspath(src), os.path.abspath(dst)
        if src == dst:
            return dst
        whole = is_folder(src) or is_link(src)
        if is_folder(src) and path_key(dst).startswith(path_key(src) + os.sep):
            raise StepError("A folder can't be moved into itself.")
        self.make_folders(os.path.dirname(dst))
        for _attempt in range(100):
            target = dst
            if not exact and not fileops._only_case_differs(src, dst):
                target = free_name(dst, folder=whole)
            entry = self._begin(self._describe(src, target, kind, info))
            try:
                if whole:
                    fileops.rename_folder(src, target)
                else:
                    fileops.move_file(src, target)
            except OtherDrive:
                self._drop(entry)
                if is_link(src):
                    raise StepError("A link can't be moved to another drive.") from None
                self._move_across(src, target, info)
                return target
            except NameTaken:
                self._drop(entry)
                if exact:
                    raise
                continue
            except StepError:
                self._drop(entry)
                raise
            self._done(entry)
            return target
        raise StepError("Other files keep taking that name.")

    def move_set(self, src: str, dst: str, along: Sequence[str] = (), **info: Any) -> list[tuple[str, str]]:
        """Move a file with its companions, all of them or none. Returns (from, to) for each, the file first.

        They get the same number when a name is taken. A saved page and its folder can't get one,
        so for them that's an error.
        """
        along = [path for path in along if os.path.lexists(path)]
        if not along:
            return [(src, self.move(src, dst, **info))]
        fixed = companions.keeps_name(along)
        if fixed:
            dst = os.path.join(os.path.dirname(dst), os.path.basename(src))
        base, extension = os.path.splitext(os.path.abspath(dst))
        mark = self.mark()
        for number in count(1):
            target = f"{base} ({number}){extension}" if number > 1 else base + extension
            moves = [(src, target), *companions.targets(src, target, along)]
            taken = next((new for old, new in moves
                          if os.path.lexists(new) and not fileops._only_case_differs(old, new)), None)
            if taken and fixed:
                raise NameTaken(f"{os.path.basename(taken)} is already there, and a saved page can't get another "
                                "name without losing its pictures.")
            if taken:
                continue
            try:
                for old, new in moves:
                    self.move(old, new, exact=True, **info)
            except StepError as exc:
                problems = self.roll_back(mark)
                if isinstance(exc, NameTaken) and not problems and not fixed and number < 100:
                    continue
                raise StepError(" ".join([str(exc), *problems])) from exc
            return moves
        raise AssertionError("unreachable")

    def move_again(self, current: str, dst: str) -> str:
        """Move on something this run already moved. Undo still takes it back to where it started."""
        entry = next(item for item in reversed(self._entries)
                     if path_key(item["operation"]["src"]) == path_key(current))
        before = entry["operation"]
        self.make_folders(os.path.dirname(dst))
        whole = is_folder(before["src"])
        for _attempt in range(100):
            target = free_name(dst, folder=whole)
            entry["operation"] = {**before, "src": target, "via": before["src"]}
            self._begin(entry["operation"], entry)
            try:
                (fileops.move_folder if whole else fileops.move_file)(before["src"], target)
            except StepError as exc:
                entry["operation"] = before
                self._begin(before, entry)
                self._finished.append(entry["entry_id"])
                if isinstance(exc, NameTaken):
                    continue
                raise
            self._finished.append(entry["entry_id"])
            return target
        raise StepError("Other files keep taking that name.")

    def _move_across(self, src: str, dst: str, info: dict[str, Any]) -> None:
        """Move a folder to another drive one file at a time."""
        self._refuse_links(src)
        try:
            self._pour(src, dst, Merged(), None, info)
        except OSError as exc:
            fileops._raise_readable(exc, src)

    @staticmethod
    def _refuse_links(src: str) -> None:
        for folder, folders, files in os.walk(src):
            for name in folders + files:
                if is_link(os.path.join(folder, name)):
                    raise StepError(f"{name} is a link, and a link can't be moved to another drive.")

    def place_folder(self, src: str, dst: str, *, log: Callable[[str], None] | None = None,
                     **info: Any) -> Merged | None:
        """Move a folder to *dst*, merging when a folder is already there. Returns the merge, if any."""
        if is_folder(dst) and not fileops._only_case_differs(src, dst):
            return self.merge(src, dst, log=log, **info)
        self.move(src, dst, **info)
        return None

    def merge(self, src: str, dst: str, *, log: Callable[[str], None] | None = None, **info: Any) -> Merged:
        """Move everything in *src* into *dst*. Nothing in *dst* is replaced.

        A different file with the same name arrives with a number added. An identical one
        is kept once. Stops at the first problem, so the caller can roll back.
        """
        src, dst = os.path.abspath(src), os.path.abspath(dst)
        result = Merged()
        try:
            if path_key(src) == path_key(dst) or (os.path.exists(dst) and os.path.samefile(src, dst)):
                if log:
                    log("    Skipped merge: source and destination are the same path")
                return result
            if path_key(dst).startswith(path_key(src) + os.sep):
                raise StepError("A folder can't be moved into itself.")
            if os.path.isdir(dst) and os.stat(src).st_dev != os.stat(dst).st_dev:
                self._refuse_links(src)
            self._pour(src, dst, result, log, info)
        except OSError as exc:
            fileops._raise_readable(exc, src)
        return result

    def _pour(self, src: str, dst: str, result: Merged, log: Callable[[str], None] | None,
              info: dict[str, Any]) -> None:
        created = not os.path.lexists(dst)
        self.make_folders(dst)
        for name in sorted(os.listdir(src)):
            self.keep_going()
            source, target = os.path.join(src, name), os.path.join(dst, name)
            if is_folder(source):
                if is_folder(target):
                    self._pour(source, target, result, log, info)
                    continue
                if not os.path.lexists(target) and os.stat(source).st_dev != os.stat(dst).st_dev:
                    self._pour(source, target, result, log, info)
                    continue
            elif (seen := self._seen_identical(source, target)) is not None:
                self._remove_copy(source, target, seen, info)
                result.identical += 1
                if log:
                    log(f"    Already there: {name}")
                continue
            placed = self.move(source, target, **info)
            result.moved += 1
            if os.path.normcase(placed) != os.path.normcase(target):
                result.renamed += 1
                if log:
                    log(f"    Kept both: {name} is now {os.path.basename(placed)}")
            elif log:
                log(f"    Moved: {name}")
        if created:
            try:
                shutil.copystat(src, dst)
            except OSError:
                pass  # the folder's own date is nice to keep, not a reason to stop
        self._remove_empty(src)

    @staticmethod
    def _seen_identical(source: str, target: str) -> _Seen | None:
        """Compare two files. Returns how both looked beforehand, or None when they differ."""
        if is_link(source) or is_link(target) or not os.path.isfile(target) or not os.access(source, os.W_OK):
            return None  # a write-protected copy isn't ours to remove, so it's kept as well
        try:
            if any(fileops._in_cloud(os.lstat(path)) for path in (source, target)):
                return None  # comparing them would download them
            seen = fileops.stamp(source), fileops.stamp(target)
            return seen if fileops.same_content(source, target) else None
        except OSError:
            return None  # unreadable, so keep both

    def _remove_copy(self, copy: str, kept: str, seen: _Seen, info: dict[str, Any]) -> None:
        """Remove *copy*, which held the same bytes as *kept* when both were *seen*. Undo makes it again."""
        entry = self._begin({**self._describe(copy, kept, "duplicate", info), "kept_mtime_ns": seen[1][1]})
        try:
            if (fileops.stamp(copy), fileops.stamp(kept)) != seen:
                raise StepError(f"{os.path.basename(copy)} changed while it was being compared.")
            os.remove(copy)
        except StepError:
            self._drop(entry)
            raise
        except OSError as exc:
            self._drop(entry)
            fileops._raise_readable(exc, copy)
        self._done(entry)

    def hard_link(self, kept: str, copy: str) -> None:
        """Make *copy* another name for *kept*, so the bytes are stored once.

        The link is made next to the copy and swapped in, so the name never disappears.
        """
        kept, copy = os.path.abspath(kept), os.path.abspath(copy)
        for path in (kept, copy):
            if is_link(path) or not os.path.isfile(path):
                raise StepError(f"{os.path.basename(path)} isn't an ordinary file.")
        try:
            if os.path.samefile(kept, copy):
                raise StepError("It's already linked to the file that's kept.")
            if os.stat(kept).st_dev != os.stat(copy).st_dev:
                raise StepError("It's on another drive, and a hard link can't cross drives.")
            if not os.access(copy, os.W_OK):
                raise StepError("It's read-only, so it was left alone.")
            seen = fileops.stamp(kept), fileops.stamp(copy)
            operation = {**self._describe(copy, kept, "hardlink", {}), "kept_mtime_ns": seen[0][1]}
            if not fileops.same_content(kept, copy):
                raise StepError("It isn't identical to the file that's kept.")
        except OSError as exc:
            fileops._raise_readable(exc, copy)
        entry = self._begin(operation)
        temp = fileops.temp_name(os.path.dirname(copy))
        try:
            os.link(kept, temp)
            if not os.path.samefile(kept, temp):
                raise StepError("The new link doesn't lead to the file that's kept.")
            if (fileops.stamp(kept), fileops.stamp(copy)) != seen:
                raise StepError("One of the two changed while they were being compared.")
            os.replace(temp, copy)
        except StepError:
            fileops._discard(temp, kept)
            self._drop(entry)
            raise
        except OSError as exc:
            fileops._discard(temp, kept)
            self._drop(entry)
            if getattr(exc, "winerror", None) == 1142 or exc.errno == errno.EMLINK:
                raise StepError("The file that's kept already has as many links as the drive allows.") from exc
            if getattr(exc, "winerror", None) in (1, 50) or exc.errno in (errno.ENOTSUP, errno.EPERM):
                raise StepError("This drive doesn't support hard links.") from exc
            fileops._raise_readable(exc, copy)
        self._done(entry)

    def recycle(self, path: str) -> None:
        """Send a file to the Recycle Bin. Undo takes it out again."""
        path = fileops.full_name(os.path.abspath(path))
        entry = self._begin(self._describe(path, "", "recycle", {}))
        try:
            fileops.recycle(path)
        except StepError:
            self._drop(entry)
            raise
        self._done(entry)

    def tidy(self, folder: str) -> None:
        """Clear what a run that was cut off left half made in *folder*. Looks only once per run."""
        if path_key(folder) not in self._tidied:
            self._tidied.add(path_key(folder))
            _clear_unfinished_copies(folder)

    def convert(self, original: str, made: str, wanted: str) -> str:
        """Put *made*, a finished temporary file, at *wanted* and recycle the *original* it came from.

        Returns where it went, which has a number added when *wanted* is taken.
        """
        original = fileops.full_name(os.path.abspath(original))
        for _attempt in range(100):
            target = free_name(os.path.abspath(wanted))
            size, mtime_ns = fileops.stamp(original)
            operation = {**self._describe(made, target, "convert", {}), "dst": original,
                         "original_size": size, "original_mtime_ns": mtime_ns}
            entry = self._begin(operation)
            try:
                fileops.move_file(made, target)
            except NameTaken:
                self._drop(entry)
                continue
            except StepError:
                self._drop(entry)
                raise
            try:
                fileops.recycle(original)
            except StepError:
                fileops._discard(target)
                self._drop(entry)
                raise
            self._done(entry)
            return target
        raise StepError("Other files keep taking that name.")

    def write(self, path: str, content: bytes) -> None:
        """Create or replace a small file that UniFile makes itself, such as a sidecar.

        The history keeps what it held before, so undo can bring that back.
        """
        path = os.path.abspath(path)
        old: dict[str, Any] = {}
        temp = fileops.temp_name(os.path.dirname(path))
        try:
            if os.path.lexists(path):
                info = os.lstat(path)
                if not stat.S_ISREG(info.st_mode) or fileops.leads_elsewhere(info):
                    raise StepError(f"{os.path.basename(path)} is a folder or a link, so it was left alone.")
                if fileops._in_cloud(info):
                    raise StepError(f"{os.path.basename(path)} is only in the cloud, so it was left alone.")
                if info.st_size > _LARGEST_KEPT:
                    raise StepError(f"{os.path.basename(path)} is too big to be kept in the undo history.")
                with open(path, "rb") as file:
                    before = file.read()
                if before == content:
                    return
                old = {"original_size": len(before), "original_mtime_ns": info.st_mtime_ns,
                       "before": base64.b64encode(zlib.compress(before)).decode("ascii")}
            with open(temp, "xb") as file:
                file.write(content)
            fileops._flush(temp)
            size, mtime_ns = fileops.stamp(temp)
        except OSError as exc:
            fileops._discard(temp)
            fileops._raise_readable(exc, path)
        try:
            entry = self._begin({"type": "write", "src": path, "dst": "", "timestamp": datetime.now().isoformat(),
                                 "size": size, "mtime_ns": mtime_ns, "temp": temp, **old})
        except BaseException:
            fileops._discard(temp)
            raise
        try:
            if not old:
                fileops._rename_new(temp, path)
            elif not _is_back(path, old["original_size"], old["original_mtime_ns"]):
                raise StepError(f"{os.path.basename(path)} was changed by another program, so it was left alone.")
            else:
                with fileops.unlocked(path):
                    os.replace(temp, path)
        except (StepError, OSError) as exc:
            fileops._discard(temp)
            self._drop(entry)
            if isinstance(exc, StepError):
                raise
            fileops._raise_readable(exc, path)
        self._done(entry)

    def _remove_empty(self, folder: str) -> None:
        try:
            if os.listdir(folder):
                return
            entry = self._begin({"type": "rmdir", "src": "", "dst": folder})
        except OSError:
            return
        try:
            with fileops.unlocked(folder):
                os.rmdir(folder)
        except OSError:
            self._drop(entry)
        else:
            self._done(entry)

    # Ending ----------------------------------------------------------------

    def mark(self) -> int:
        """Return a point that ``roll_back`` can return to."""
        return len(self._entries)

    def roll_back(self, mark: int = 0) -> list[str]:
        """Take back everything since *mark*. Returns what couldn't be taken back and why."""
        entries, conn = self._entries[mark:], self._conn
        if not entries or conn is None:
            return []
        try:
            self._write_finished(conn)
            conn.commit()
        except sqlite3.Error:
            conn.rollback()
        else:
            self._finished.clear()
        result = undo_entries(conn, entries[::-1])
        back = set(result["undone"])
        self._entries[mark:] = [entry for entry in entries if entry["entry_id"] not in back]
        try:
            conn.executemany("DELETE FROM operation_entries WHERE entry_id=?", [(item,) for item in back])
            conn.commit()
        except sqlite3.Error:
            conn.rollback()
        return result["problems"]

    def close(self) -> None:
        """End the run and add it to the history."""
        conn = self._conn
        if conn is None:
            return
        try:
            self._write_finished(conn)
            conn.commit()
            self._finished.clear()
            known = {entry["entry_id"] for entry in self._entries}
            # Ctrl+C can land between a change and the note that it's done.
            self._entries += [entry for entry in _settle(conn, self.batch_id) if entry["entry_id"] not in known]
            conn.commit()
            if self._entries and all(entry["operation"]["type"] == "mkdir" for entry in self._entries):
                self.roll_back()  # nothing went into the new folders, so don't leave them behind
                conn.executemany("DELETE FROM operation_entries WHERE entry_id=?",
                                 [(entry["entry_id"],) for entry in self._entries])
                self._entries.clear()
            _finish_batch(conn, self.batch_id)
            conn.commit()
        except (OSError, sqlite3.Error):
            conn.rollback()  # the next start settles the run from what is on disk
        finally:
            self._conn = None
            conn.close()
            if self._lock is not None:
                self._lock.release(remove=True)
        if self._entries:
            from unifile.cache import mirror_batch
            mirror_batch(self.batch_id)


def _finish_batch(conn: sqlite3.Connection, batch_id: int | None, **meta: Any) -> int:
    """Close a batch, or remove it when nothing in it happened. Returns the number of changes."""
    kinds = [json.loads(row[0]).get("type") for row in conn.execute(
        "SELECT operation_json FROM operation_entries WHERE batch_id=?", (batch_id,))]
    if not kinds:
        conn.execute("DELETE FROM operation_batches WHERE batch_id=?", (batch_id,))
        return 0
    count = sum(1 for kind in kinds if kind not in _UNCOUNTED) or len(kinds)
    row = conn.execute("SELECT metadata_json FROM operation_batches WHERE batch_id=?", (batch_id,)).fetchone()
    metadata = {**json.loads(row[0] or "{}"), **meta}
    metadata.pop("lock", None)
    conn.execute("UPDATE operation_batches SET status='applied', count=?, metadata_json=? WHERE batch_id=?",
                 (count, _dump(metadata), batch_id))
    return count


# Undo ------------------------------------------------------------------------

def _changed(path: str, size: Any, mtime_ns: Any) -> bool:
    """Return whether a file differs from what was recorded. Old records hold nothing to compare."""
    if size is None or mtime_ns is None:
        return False
    info = os.lstat(path)
    return info.st_size != int(size) or abs(info.st_mtime_ns - int(mtime_ns)) > fileops.DATE_SLACK_NS


def _is_back(path: str, size: Any, mtime_ns: Any) -> bool:
    """Return whether the file that used to be at *path* is there again."""
    return size is not None and mtime_ns is not None and os.path.isfile(path) and not _changed(path, size, mtime_ns)


def _drive_away(path: str) -> str:
    """Return the drive letter of *path* when that drive isn't connected."""
    drive = os.path.splitdrive(os.path.abspath(path))[0]
    return drive if drive and not os.path.exists(drive + os.sep) else ""


def _location(operation: dict[str, Any]) -> str:
    """Return where a moved item is now. A crash can leave it at the stop before the last one."""
    current, before = str(operation.get("src") or ""), str(operation.get("via") or "")
    if before and not os.path.lexists(current) and os.path.lexists(before):
        return before
    return current


def _is_there(operation: dict[str, Any]) -> bool:
    """Return whether what a move put somewhere is still there, and not something newer with its name."""
    src = _location(operation)
    if not os.path.lexists(src):
        return False
    if operation.get("folder"):
        return not operation.get("id") or fileops.identity(src) == operation["id"]
    return not _changed(src, operation.get("size"), operation.get("mtime_ns"))


def _standing(operation: dict[str, Any]) -> str:
    """Tell where one change stands before it's taken back. Raises StepError with the reason when it can't be.

    "ready" to go back, "gone" when it isn't where it was put, "back" when it has already returned, and
    "twice" when the old file has returned but the new one is still there. A cut-off undo leaves the last two.
    """
    kind = operation.get("type", "move")
    src, dst = _location(operation), str(operation.get("dst") or "")
    size, mtime_ns = operation.get("size"), operation.get("mtime_ns")
    old = (operation.get("original_size"), operation.get("original_mtime_ns")) if kind == "convert" else (size, mtime_ns)
    taken = NameTaken("another file is in its old place now.")
    if kind == "write":
        if away := _drive_away(src):
            raise StepError(f"{away} isn't connected. Try again when it is.")
        if not os.path.lexists(src):
            return "gone"
        if not _changed(src, size, mtime_ns):
            return "ready"
        if _is_back(src, operation.get("original_size"), operation.get("original_mtime_ns")):
            return "back"
        raise StepError("it was changed after UniFile wrote it, so it was left as it is.")
    if kind == "recycle":
        if _is_back(dst, *old):
            return "back"
        if os.path.lexists(dst):
            raise taken
        fileops.find_recycled(dst, *old)
        return "ready"
    if not src or not dst:
        raise StepError("the history entry has no source or destination.")
    if away := _drive_away(src):
        raise StepError(f"{away} isn't connected. Try again when it is.")
    if kind == "hardlink":
        if not (os.path.isfile(src) and os.path.isfile(dst) and os.path.samefile(src, dst)):
            if _is_back(dst, *old):
                return "back"
            raise StepError("the two files aren't linked any more.")
        if _changed(src, size, operation.get("kept_mtime_ns")):
            raise StepError("it was changed after the two were linked, so both were left as they are.")
        return "ready"
    if operation.get("folder"):
        if not _is_there(operation):
            returned = operation.get("id") and os.path.isdir(dst) and fileops.identity(dst) == operation["id"]
            return "back" if returned else "gone"
    elif not os.path.lexists(src):
        return "back" if _is_back(dst, *old) else "gone"
    if os.path.lexists(dst) and not fileops._only_case_differs(src, dst):
        if operation.get("folder") or not _is_back(dst, *old):
            raise taken
        if kind == "duplicate":
            return "back"
        if _changed(src, size, mtime_ns) or (kind != "convert" and not fileops.same_content(src, dst)):
            raise taken
        return "twice"
    if kind == "duplicate":
        if not os.path.isfile(src) or _changed(src, size, operation.get("kept_mtime_ns")):
            raise StepError("the copy that was kept has changed since.")
        return "ready"
    if not operation.get("folder") and os.path.isfile(src) and _changed(src, size, mtime_ns):
        raise StepError(f"{os.path.basename(src)} was changed after it was made, so it was kept." if kind == "convert"
                        else "it was changed after the move, so it was left where it is.")
    if kind == "convert":
        fileops.find_recycled(dst, *old)
    return "ready"


def _remove_made(path: str) -> None:
    with fileops.unlocked(path):
        fileops.delete_file(path)


def _undo_one(operation: dict[str, Any]) -> str:
    """Take back one change and return "undone", or "skipped" when there's nothing there to take back."""
    kind = operation.get("type", "move")
    src, dst = _location(operation), str(operation.get("dst") or "")
    if kind == "mkdir":
        try:
            os.rmdir(src)  # only ever succeeds on an empty folder
        except OSError:
            return "skipped"
        return "undone"
    if kind == "rmdir":
        fileops.make_folders(dst)
        return "undone"
    standing = _standing(operation)
    if standing != "ready":
        if standing == "twice":
            _remove_made(src)
        return "skipped" if standing == "gone" else "undone"
    if kind == "write":
        _unwrite(src, operation)
        return "undone"
    if kind == "recycle":
        fileops.restore_recycled(dst, operation.get("size"), operation.get("mtime_ns"))
        return "undone"
    if kind == "hardlink":
        _split_link(src, dst, operation)
        return "undone"
    if kind == "duplicate":
        fileops.make_folders(os.path.dirname(dst))
        fileops.copy_file(src, dst)
        fileops.make_own(dst, operation["mtime_ns"])
        return "undone"
    if kind == "convert":
        fileops.restore_recycled(dst, operation.get("original_size"), operation.get("original_mtime_ns"))
        _remove_made(src)
        return "undone"
    fileops.make_folders(os.path.dirname(dst))
    if not is_folder(src) and not is_link(src):
        fileops.move_file(src, dst)
        return "undone"
    fileops.move_folder(src, dst)
    return "undone"


def _unwrite(path: str, operation: dict[str, Any]) -> None:
    """Give a file UniFile wrote its old contents and date back, or remove it when it was new."""
    if operation.get("before") is None:
        _remove_made(path)
        return
    temp = fileops.temp_name(os.path.dirname(path))
    try:
        with open(temp, "xb") as file:
            file.write(zlib.decompress(base64.b64decode(operation["before"])))
        os.utime(temp, ns=(operation["original_mtime_ns"], operation["original_mtime_ns"]))
        with fileops.unlocked(path):
            os.replace(temp, path)
    except OSError as exc:
        fileops._discard(temp)
        fileops._raise_readable(exc, path)


def _split_link(kept: str, link: str, operation: dict[str, Any]) -> None:
    """Turn a hard link back into a file of its own."""
    temp = ""
    try:
        temp = fileops._copy_to_temp(link, os.path.dirname(link))
        fileops.make_own(temp, operation["mtime_ns"])
        with fileops.unlocked(link, kept):
            os.replace(temp, link)
    except OSError as exc:
        fileops._discard(temp)
        fileops._raise_readable(exc, link)


_Places = dict[str, list[dict[str, Any]]]


def _places(entries: list[dict[str, Any]]) -> _Places:
    """Sort the moves in *entries* by where they put something."""
    places: _Places = {}
    for entry in entries:
        if entry["operation"].get("type", "move") in ("move", "rename"):
            places.setdefault(path_key(_location(entry["operation"])), []).append(entry)
    return places


def _in_the_way(places: _Places, entry: dict[str, Any], tried: Container[int]) -> dict[str, Any] | None:
    """Return the other move of the same undo that has put something in *entry*'s old place."""
    old_place = str(entry["operation"].get("dst") or "")
    if not old_place or not os.path.lexists(old_place):
        return None
    return next((other for other in places.get(path_key(old_place), ())
                 if other is not entry and other["entry_id"] not in tried
                 and path_key(_location(other["operation"])) == path_key(old_place)
                 and _is_there(other["operation"])), None)


def can_undo(entries: list[dict[str, Any]]) -> bool:
    """Return whether undoing *entries* would put anything back right now."""
    places = _places(entries)
    for entry in entries:
        if entry["operation"].get("type") in _UNCOUNTED:
            continue
        try:
            if _standing(entry["operation"]) != "gone":
                return True
        except NameTaken:
            if _in_the_way(places, entry, ()) is not None:
                return True
        except (StepError, OSError):
            continue
    return False


def undo_entries(conn: sqlite3.Connection, entries: list[dict[str, Any]]) -> dict[str, Any]:
    """Take back *entries*, newest first, and save each one's status as it's done.

    A file that isn't where it was put is "skipped". It can be tried again by undoing its run
    once more, for instance after undoing the newer run that moved it on.
    """
    result: dict[str, Any] = {"restored": 0, "skipped": 0, "errors": 0, "problems": [], "undone": [],
                              "operations": []}
    places = _places(entries)
    tried: set[int] = set()
    for folder in {os.path.dirname(str(entry["operation"].get("dst") or "")) for entry in entries}:
        _clear_unfinished_copies(folder)  # from an undo that was cut off
    aside: list[dict[str, Any]] = []
    made: list[dict[str, Any]] = []  # folders the run made, which can't go until every file has left them
    for entry in entries:
        operation = entry["operation"]
        kind = operation.get("type")
        tried.add(entry["entry_id"])
        try:
            if (blocker := _in_the_way(places, entry, tried)) is not None:
                # Two files traded places, so one has to step aside first.
                old_place = str(operation["dst"])
                _relocate(conn, blocker, old_place,
                          os.path.join(os.path.dirname(old_place), f"~{uuid.uuid4().hex[:12]}.unifile-undo"))
                aside.append(blocker)
            status = _undo_one(operation)
        except (StepError, OSError) as exc:
            result["errors"] += 1
            result["problems"].append(f"{os.path.basename(str(operation.get('dst') or operation.get('src') or '?'))}: "
                                      f"{exc}")
            continue
        if kind in _HOUSEKEEPING and status == "skipped":
            made.append(entry)
            continue
        _set_status(conn, entry, status)
        if status == "undone":
            result["undone"].append(entry["entry_id"])
        if kind in _UNCOUNTED:
            continue
        if status == "undone":
            result["restored"] += 1
            result["operations"].append(operation)
        else:
            result["skipped"] += 1
            result["problems"].append(f"{os.path.basename(str(operation.get('dst')))}: "
                                      "it isn't where it was put any more.")
    for entry in made:
        if _undo_one(entry["operation"]) == "undone" or not os.path.isdir(entry["operation"]["src"]):
            _set_status(conn, entry, "undone")
            result["undone"].append(entry["entry_id"])
    for entry in aside:
        parked = str(entry["operation"]["src"])
        if entry["entry_id"] not in result["undone"] and os.path.lexists(parked):
            try:  # its own undo failed, so give it a proper name again
                _relocate(conn, entry, parked, free_name(str(entry["operation"]["via"]), folder=is_folder(parked)))
            except (StepError, OSError):
                result["problems"].append(f"{parked}: it was set aside here and couldn't be moved on.")
    return result


def _set_status(conn: sqlite3.Connection, entry: dict[str, Any], status: str) -> None:
    conn.execute("UPDATE operation_entries SET status=?, undone_at=? WHERE entry_id=?",
                 (status, datetime.now().isoformat(), entry["entry_id"]))
    conn.commit()


def _relocate(conn: sqlite3.Connection, entry: dict[str, Any], now: str, new: str) -> None:
    """Rename a moved item within its folder and record where it went."""
    entry["operation"] = {**entry["operation"], "src": new, "via": now}
    conn.execute("UPDATE operation_entries SET operation_json=? WHERE entry_id=?",
                 (_dump(entry["operation"]), entry["entry_id"]))
    conn.commit()
    (fileops.rename_folder if is_folder(now) else fileops.move_file)(now, new)


# Recovery ----------------------------------------------------------------------

def _happened(operation: dict[str, Any]) -> bool:
    """Work out from the disk whether a step that was started also finished."""
    kind = operation.get("type", "move")
    src, dst = str(operation.get("src") or ""), str(operation.get("dst") or "")
    if kind == "mkdir":
        return os.path.isdir(src)
    if kind == "write":
        if _drive_away(src) or os.path.lexists(src) and not _changed(src, operation["size"], operation["mtime_ns"]):
            return True
        fileops._discard(str(operation.get("temp") or ""))
        return False
    if not os.path.lexists(dst):  # it left. Where it went may be a drive that's unplugged right now
        return True
    if kind == "rmdir":
        return False
    if operation.get("via"):
        return True  # it had already left its first place, and _location() finds it
    size, mtime_ns = operation.get("size"), operation.get("mtime_ns")
    if kind == "hardlink":
        if os.path.exists(src) and os.path.samefile(src, dst):
            return True
        _clear_unfinished_copies(os.path.dirname(dst), src)
        return False
    if operation.get("folder") and operation.get("id"):
        return fileops.identity(dst) != operation["id"]
    if kind == "convert":
        if _changed(dst, operation.get("original_size"), operation.get("original_mtime_ns")):
            return True  # another file has the name now
        if os.path.isfile(src) and not _changed(src, size, mtime_ns):
            fileops._discard(src)  # the original is still there, so the new file isn't needed
        return False
    if kind in ("duplicate", "recycle"):
        return _changed(dst, size, mtime_ns)
    if fileops._only_case_differs(src, dst):
        return os.path.basename(src) in os.listdir(os.path.dirname(src))
    if operation.get("folder"):
        return os.path.lexists(src)
    arrived = os.path.lexists(src) and not _changed(src, size, mtime_ns)
    if _changed(dst, size, mtime_ns):  # another file has the old name now, or it was edited before it could go
        if arrived or _drive_away(src):
            return True
    elif arrived:
        if not fileops.same_content(src, dst):
            return True
        fileops._discard(src)  # a move to another drive ends by removing the original, and that's still there
        return False
    _clear_unfinished_copies(os.path.dirname(src), dst)
    return False


def _clear_unfinished_copies(folder: str, original: str = "") -> None:
    """Remove copies in *folder* that were never finished. The original of each is still in place."""
    try:
        for name in os.listdir(folder or os.curdir):
            path = os.path.join(folder, name)
            if _TEMP_COPY.fullmatch(name) and (not original or os.path.getsize(path) <= os.path.getsize(original)):
                fileops._discard(path)
    except OSError:
        pass  # an extra copy does no harm


def _settle(conn: sqlite3.Connection, batch_id: int | None) -> list[dict[str, Any]]:
    """Keep the started steps that turn out to have happened and forget the others. Returns the kept ones."""
    kept = []
    for entry_id, payload in conn.execute("SELECT entry_id, operation_json FROM operation_entries "
                                          "WHERE batch_id=? AND status='started'", (batch_id,)).fetchall():
        operation = json.loads(payload)
        if _happened(operation):
            conn.execute("UPDATE operation_entries SET status='applied' WHERE entry_id=?", (entry_id,))
            kept.append({"entry_id": entry_id, "operation": operation})
        else:
            conn.execute("DELETE FROM operation_entries WHERE entry_id=?", (entry_id,))
    return kept


def recover() -> list[dict[str, Any]]:
    """Settle runs that were cut off. Returns the ones that had changed something."""
    from unifile.cache import _open_operation_log, _operation_log_path, mirror_batch
    conn = _open_operation_log()
    if conn is None:
        return []
    found = []
    try:
        rows = conn.execute("SELECT batch_id, timestamp, source_dir, mode, metadata_json FROM operation_batches "
                            "WHERE status=?", (RUNNING,)).fetchall()
        for batch_id, timestamp, source_dir, mode, metadata in rows:
            lock_name = os.path.basename(str(json.loads(metadata or "{}").get("lock") or f"run-{batch_id}"))
            lock = ProcessLock(os.path.join(os.path.dirname(_operation_log_path()), lock_name))
            if not lock.acquire():
                continue  # that run is still going
            try:
                status = conn.execute("SELECT status FROM operation_batches WHERE batch_id=?", (batch_id,)).fetchone()
                if status is None or status[0] != RUNNING:
                    continue  # it ended by itself a moment ago
                _settle(conn, batch_id)
                count = _finish_batch(conn, batch_id, interrupted=True)
                conn.commit()
            except OSError:  # one of its files is in use, so the next start tries again
                conn.rollback()
                continue
            finally:
                lock.release(remove=True)
            if count:
                mirror_batch(batch_id)
                found.append({"batch_id": batch_id, "timestamp": timestamp, "source_dir": source_dir,
                              "mode": mode, "count": count})
    except sqlite3.Error:
        conn.rollback()
    finally:
        conn.close()
    return found
