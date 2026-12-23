"""Qt-free polling watch daemon for settled file arrivals."""
from __future__ import annotations

import os
import signal
import threading
import time
from collections.abc import Callable, Iterable
from datetime import datetime
from pathlib import Path
from typing import Any

from unifile.cli_scan import (
    DEFAULT_MIN_CONFIDENCE,
    _build_ext_map,
    _destination_for_category,
    _effective_categories,
    _effective_rules,
    _inside,
    _walk,
    move_item,
    plan_file_action,
)
from unifile.config import is_protected
from unifile.fileops import StepError, is_gone, path_key
from unifile.journal import Journal
from unifile.walker import Skipped, every_file, inside_project

WATCH_SCHEMA_VERSION = "1"
DEFAULT_SETTLE_SECONDS = 0.5
DEFAULT_POLL_SECONDS = 0.25


def _signature(path: Path) -> tuple[int, int]:
    stat = path.stat()
    return stat.st_size, stat.st_mtime_ns


def _by_key(files: dict[str, tuple[int, int]]) -> dict[str, tuple[int, int]]:
    return {path_key(path): signature for path, signature in files.items()}


def _signatures(paths: Iterable[str]) -> dict[str, tuple[int, int] | None]:
    signatures: dict[str, tuple[int, int] | None] = {}
    for path in paths:
        try:
            signatures[path] = _signature(Path(path))
        except OSError:
            signatures[path] = None
    return signatures


class _OtherDrive(OSError):
    """There's another drive where the watched folder used to be."""


class WatchDaemon:
    """Poll a directory, settle arrivals, and classify each file once.

    Existing files are treated as the initial baseline unless
    ``include_existing`` is enabled. A file must keep the same size and mtime
    for ``settle_seconds`` before it is classified, which prevents a partially
    copied download from being moved. The daemon owns no GUI state and can be
    stopped safely with ``SIGINT`` or ``SIGTERM``.
    """

    def __init__(
        self,
        source: str | os.PathLike[str],
        *,
        destination: str | os.PathLike[str] | None = None,
        apply_rules: bool = False,
        settle_seconds: float = DEFAULT_SETTLE_SECONDS,
        poll_seconds: float = DEFAULT_POLL_SECONDS,
        min_confidence: int = DEFAULT_MIN_CONFIDENCE,
        include_existing: bool = False,
    ):
        source_path = Path(source).expanduser().resolve()
        if not source_path.is_dir():
            raise ValueError(f"not a directory: {source_path}")
        destination_path = (
            Path(destination).expanduser().resolve() if destination is not None else None
        )
        if destination_path is not None and _inside(destination_path, source_path):
            raise ValueError("destination must be outside the source directory")

        self.source_path = source_path
        self.destination_path = destination_path
        self.apply_rules = bool(apply_rules)
        self.settle_seconds = max(0.0, float(settle_seconds))
        self.poll_seconds = max(0.05, float(poll_seconds))
        self.min_confidence = max(0, min(100, int(min_confidence)))
        self.categories = _effective_categories(source_path)
        self.ext_map = _build_ext_map(self.categories)
        self.rules = _effective_rules(source_path)
        self.destination_roots = [
            _destination_for_category(
                str(category.get("name", "Other")),
                self.categories,
                source_path,
                destination_path,
            )
            for category in self.categories
        ]
        self._left_alone = Skipped()
        # Files are told apart by path_key, since a folder can be renamed from "photos" to "Photos".
        self._paths: dict[str, str] = {}  # how each of them is really written
        self._online: set[str] = set()  # only in the cloud right now
        self._companions: dict[str, tuple[str, ...]] = {}  # what goes where a file goes
        self._once_downloaded: set[str] = set()  # couldn't be sorted without their content, so they get another go
        self._away = ""  # why the folder can't be watched right now
        self._device = os.stat(source_path).st_dev
        closed: set[str] = set()
        # What was there all along stays old, also when the reason it was left alone goes away. It's listed
        # first, so that a file arriving in between counts as new.
        self._before: dict[str, tuple[int, int]] = (
            {} if include_existing else _by_key(every_file(source_path, closed)))
        self._closed = {path_key(path) for path in closed}  # what couldn't be read when watching started
        self._seen = {key: self._before[key] for key in self._snapshot() if key in self._before}
        self._pending: dict[str, dict[str, Any]] = {}
        self._journal = Journal("watch", str(source_path))  # everything one run moves is undone together
        self._stop_event = threading.Event()
        self._stop_requested = False

    def _snapshot(self) -> dict[str, tuple[int, int]]:
        walk = _walk(self.source_path, self.destination_roots)
        files, paths, online, along = {}, {}, set(), {}
        for found in walk:
            key = path_key(found.path)
            files[key] = (found.info.st_size, found.info.st_mtime_ns)
            paths[key] = found.path
            if found.companions:
                along[key] = found.companions
            if found.cloud:
                online.add(key)
        self._left_alone, self._paths, self._online, self._companions = walk.skipped, paths, online, along
        return files

    def _check_drive(self) -> None:
        """Raise OSError when the watched folder isn't there or belongs to another drive now."""
        if os.stat(self.source_path).st_dev != self._device:
            raise _OtherDrive("Another drive is connected there now. Start watching again to sort what's on it.")

    def _surely_gone(self, paths: set[str]) -> set[str]:
        """Return the *paths* that are gone. A drive with a bad cable can be away while it's asked, so ask twice."""
        for _ in range(2):
            paths = {path for path in paths if is_gone(path)}
            if paths:
                self._check_drive()
        return paths

    def request_stop(self, *_signal_args) -> None:
        """Request a graceful stop; the run loop flushes settled work."""
        self._stop_requested = True
        self._stop_event.set()

    @property
    def pending_count(self) -> int:
        return len(self._pending)

    def poll_once(self, now: float | None = None) -> list[dict[str, Any]]:
        """Detect arrivals and process files that have settled."""
        current_time = time.monotonic() if now is None else float(now)
        try:
            self._check_drive()
            current = self._snapshot()
            self._check_drive()
            missing = set(self._seen) - set(current)
            gone = self._surely_gone(missing)
            self._closed -= self._surely_gone(self._closed)
        except OSError as exc:  # a drive that went to sleep or a network that dropped comes back
            told, self._away = self._away, (
                str(exc) if isinstance(exc, _OtherDrive)
                else f"The folder can't be read right now: {exc.strerror or exc}")
            return [] if told == self._away else [{
                "version": WATCH_SCHEMA_VERSION, "timestamp": datetime.now().isoformat(),
                "path": str(self.source_path), "status": "waiting", "action": "waiting", "reason": self._away,
            }]
        self._away = ""

        for path in missing:
            if path in gone:
                if path not in self._pending:  # that one still gets its event
                    del self._seen[path]
                    self._before.pop(path, None)
                    self._once_downloaded.discard(path)
            elif self._pending.pop(path, None):
                del self._seen[path]  # left alone before its turn came, so it's new again if that changes
            else:
                self._before[path] = self._seen.pop(path)
        self._open_closed(current)

        for path in [path for path in self._once_downloaded if path in current and path not in self._online]:
            self._once_downloaded.discard(path)
            self._seen.pop(path, None)
            self._before.pop(path, None)

        for path, file_signature in current.items():
            previous = self._seen.get(path, self._before.get(path))
            pending = self._pending.get(path)
            self._seen[path] = file_signature
            if previous != file_signature:
                if pending is None or tuple(pending["signature"]) != file_signature:
                    self._pending[path] = {
                        "path": self._paths[path],
                        "signature": file_signature,
                        "stable_since": current_time,
                    }
            elif pending is not None and tuple(pending["signature"]) != file_signature:
                pending["signature"] = file_signature
                pending["stable_since"] = current_time

        for path, pending in self._pending.items():
            along = _signatures(self._companions.get(path, ()))
            if pending.get("companions", {}) != along:  # its subtitles are still being written
                pending.update(companions=along, stable_since=current_time)

        ready = [
            path for path, pending in self._pending.items()
            if current_time - float(pending["stable_since"]) >= self.settle_seconds
        ]
        events: list[dict[str, Any]] = []
        for path in sorted(ready, key=str.casefold):
            pending = self._pending.pop(path, None)
            if pending is None:
                continue
            event = self._process(path, pending)
            if path in self._online:
                event["cloud_only"] = True
                if event["action"] == "error" or event["action"] == "classified" and not event["item"]["selected"]:
                    self._once_downloaded.add(path)
            events.append(event)
        return events

    def _open_closed(self, current: dict[str, tuple[int, int]]) -> None:
        """Count what can be read at last as old, since nobody knows when it came."""
        for place in list(self._closed):
            unread: set[str] = set()
            inside = {path: signature for path, signature in current.items()
                      if path == place or path.startswith(place + os.sep)}
            self._before = {**inside, **_by_key(every_file(place, unread)), **self._before}
            closed = {path_key(path) for path in unread}
            if place not in closed:
                self._closed.discard(place)
                self._closed |= closed

    def _process(self, key: str, pending: dict[str, Any]) -> dict[str, Any]:
        path, file_signature = Path(self._paths.get(key, pending["path"])), tuple(pending["signature"])
        event: dict[str, Any] = {
            "version": WATCH_SCHEMA_VERSION,
            "timestamp": datetime.now().isoformat(),
            "path": str(path),
            "status": "error",
            "action": "error",
        }
        try:
            if not path.is_file() or path.is_symlink():
                event.update(status="skipped", action="skipped", reason="file disappeared")
                return event
            if _signature(path) != file_signature:
                self._pending[key] = {
                    "path": str(path),
                    "signature": _signature(path),
                    "stable_since": time.monotonic(),
                }
                event.update(status="deferred", action="deferred", reason="file changed while settling")
                return event
            item = plan_file_action(
                path,
                source_path=self.source_path,
                destination_path=self.destination_path,
                categories=self.categories,
                ext_map=self.ext_map,
                rules=self.rules,
                min_confidence=self.min_confidence,
                reserved=set(),
                companions=self._companions.get(key, ()),
            )
            event["item"] = item
            if not item["selected"]:
                event.update(status=str(item["status"]).lower(), action="classified")
                return event
            if not self.apply_rules:
                event.update(status="pending", action="classified")
                return event
            # Moving the files before this one can have taken minutes.
            project = inside_project(str(path), str(self.source_path))
            if project:
                self._seen.pop(key, None)  # new again if that changes
                event.update(status="skipped", action="skipped", reason=f"It's in a project or app now: {project.why}")
                return event
            self._move(item)
            event.update(status="done", action="moved")
            return event
        except (StepError, OSError, TypeError, ValueError) as exc:
            event["reason"] = str(exc)
            return event

    def _move(self, item: dict[str, Any]) -> None:
        if is_protected(item["src"]):
            raise StepError("source is protected")
        move_item(self._journal, item)
        item["status"] = "Done"
        item["selected"] = False

    def run_once(self) -> list[dict[str, Any]]:
        """Run discovery and wait just long enough to flush settled arrivals."""
        with self._journal:
            events = self.poll_once()
            if not self._pending:
                return events
            deadline = time.monotonic() + self.settle_seconds + self.poll_seconds * 2 + 0.1
            while self._pending and time.monotonic() < deadline:
                time.sleep(min(self.poll_seconds, max(0.01, deadline - time.monotonic())))
                events.extend(self.poll_once())
            events.extend(self._defer_unsettled())
            return events

    def _defer_unsettled(self) -> list[dict[str, Any]]:
        events = []
        for path in sorted((pending["path"] for pending in self._pending.values()), key=str.casefold):
            events.append({
                "version": WATCH_SCHEMA_VERSION,
                "timestamp": datetime.now().isoformat(),
                "path": path,
                "status": "deferred",
                "action": "deferred",
                "reason": "file did not settle before one-shot timeout",
            })
        self._pending.clear()
        return events

    def flush_pending(self) -> list[dict[str, Any]]:
        """Finish settled work after a termination request, bounded by a grace window."""
        events: list[dict[str, Any]] = []
        deadline = time.monotonic() + max(
            1.0, self.settle_seconds + self.poll_seconds * 2
        )
        with self._journal:
            while self._pending and time.monotonic() < deadline:
                events.extend(self.poll_once())
                if self._pending:
                    time.sleep(min(self.poll_seconds, max(0.01, deadline - time.monotonic())))
        events.extend(self._defer_unsettled())
        return events

    def run(self, on_events: Callable[[list[dict[str, Any]]], None] | None = None) -> list[dict[str, Any]]:
        """Run until interrupted, then flush settled files before returning."""
        handlers: dict[int, Any] = {}
        if threading.current_thread() is threading.main_thread():
            for signal_name in ("SIGINT", "SIGTERM"):
                signal_number = getattr(signal, signal_name, None)
                if signal_number is None:
                    continue
                handlers[signal_number] = signal.getsignal(signal_number)
                signal.signal(signal_number, self.request_stop)
        events: list[dict[str, Any]] = []
        try:
            while not self._stop_event.is_set():
                batch = self.poll_once()
                if batch:
                    events.extend(batch)
                    if on_events:
                        on_events(batch)
                self._stop_event.wait(self.poll_seconds)
            batch = self.flush_pending()
            events.extend(batch)
            if batch and on_events:
                on_events(batch)
        finally:
            self._journal.close()
            for signal_number, handler in handlers.items():
                signal.signal(signal_number, handler)
        return events

    def result(self, events: list[dict[str, Any]]) -> dict[str, Any]:
        """Return a stable summary suitable for JSON or log consumers."""
        return {
            "version": WATCH_SCHEMA_VERSION,
            "source": str(self.source_path),
            "destination": str(self.destination_path) if self.destination_path else "",
            "apply_rules": self.apply_rules,
            "settle_seconds": self.settle_seconds,
            "poll_seconds": self.poll_seconds,
            "stopped": self._stop_requested,
            "events": events,
            "left_alone": self._left_alone.to_dict(),
            "cloud_only": sum(1 for event in events if event.get("cloud_only")),
            "detected": sum(1 for event in events if event.get("status") != "waiting"),
            "moved": sum(1 for event in events if event.get("action") == "moved"),
            "errors": sum(1 for event in events if event.get("status") == "error"),
            "deferred": sum(1 for event in events if event.get("status") == "deferred"),
        }
