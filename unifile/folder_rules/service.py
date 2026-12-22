"""UniFile -- folder rules: one place for the window, the watcher and the command line."""
from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable
from typing import Any

from unifile.folder_rules.activity import Activity, path_key
from unifile.folder_rules.model import RuleStore
from unifile.folder_rules.planner import FileEntry, FolderPlan, plan_folder, scan_files
from unifile.folder_rules.runner import (
    AUTO,
    RunResult,
    UndoResult,
    restore_layout,
    run_plan,
    save_layout,
    undo_run,
)

POLL_SECONDS = 3.0
SLOWEST_POLL = 300.0
RETRY_SECONDS = 30.0
SLOWEST_RETRY = 900.0
FAILED_RETRY = 6 * 3600.0  # a failure is logged each time, so don't repeat it all day


class FolderRules:
    """Load rule sets and organize folders. Only one run happens at a time."""

    def __init__(self, store: RuleStore | None = None, activity: Activity | None = None):
        self.store = store or RuleStore()
        self.activity = activity or Activity()
        self._busy = threading.RLock()

    def document(self) -> dict[str, Any]:
        return self.store.load()

    def find(self, wanted: str) -> dict[str, Any] | None:
        """Find a rule set by id, name or folder."""
        for item in self.document()["sets"]:
            if wanted == item["id"] or wanted.casefold() == item["name"].casefold() \
                    or path_key(os.path.abspath(wanted)) == path_key(item["folder"]):
                return item
        return None

    def preview(self, ruleset: dict[str, Any], document: dict[str, Any] | None = None, *, redo: bool = False,
                files: list[FileEntry] | None = None, cancel: Callable[[], bool] | None = None) -> FolderPlan:
        document = document or self.document()
        return plan_folder(ruleset, document["tags"], activity=self.activity, redo=redo, files=files,
                           other_roots=[item["folder"] for item in document["sets"] if item["enabled"]], cancel=cancel)

    def apply(self, plan: FolderPlan, *, trigger: str = "you", only: set[str] | None = None,
              progress: Callable[[int, int], None] | None = None,
              cancel: Callable[[], bool] | None = None) -> RunResult:
        with self._busy:
            return run_plan(plan, self.activity, trigger=trigger, only=only, progress=progress, cancel=cancel)

    def organize(self, ruleset: dict[str, Any], document: dict[str, Any] | None = None, *, trigger: str = "you",
                 redo: bool = False, files: list[FileEntry] | None = None,
                 cancel: Callable[[], bool] | None = None) -> tuple[FolderPlan, RunResult]:
        with self._busy:
            plan = self.preview(ruleset, document, redo=redo, files=files, cancel=cancel)
            return plan, self.apply(plan, trigger=trigger, cancel=cancel)

    def undo(self, run_id: int | None = None, origins: set[str] | None = None) -> UndoResult:
        with self._busy:
            run_id = self.activity.last_undoable_run() if run_id is None else run_id
            return UndoResult() if run_id is None else undo_run(self.activity, run_id, origins)

    def save_layout(self, ruleset: dict[str, Any]) -> int:
        with self._busy:
            return save_layout(self.activity, ruleset)

    def restore_layout(self, ruleset: dict[str, Any], layout: dict[str, Any]) -> UndoResult:
        with self._busy:
            return restore_layout(self.activity, ruleset, layout)


class _WatchLock:
    """Let only one UniFile watch at a time. The system frees it if the program dies."""

    def __init__(self, path: str):
        self._path = path
        self._handle: Any = None

    def acquire(self) -> bool:
        if self._handle is not None:
            return True
        os.makedirs(os.path.dirname(self._path), exist_ok=True)
        handle = open(self._path, "a+b")
        try:
            handle.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            handle.close()
            return False
        self._handle = handle
        return True

    def release(self) -> None:
        if self._handle is not None:
            self._handle.close()  # closing the file gives the lock back
            self._handle = None


class _Watched:
    """What the watcher remembers about one folder between checks."""

    def __init__(self) -> None:
        self.seen: dict[str, tuple[tuple[int, int], float]] = {}
        self.done: dict[str, tuple[int, int]] = {}
        self.retry: dict[str, tuple[float, float]] = {}
        self.next_poll = 0.0
        self.next_full = 0.0
        self.baseline_known = False
        self.status = ""


class FolderWatcher:
    """Check watched folders in a background thread and organize files once they settle.

    Polling works the same on local disks, network shares and removable drives. The
    pause between checks grows with the time a check takes, so big folders stay cheap.
    ``on_event(kind, payload)`` is called from the thread with "status" and
    ``(set_id, text)``, or "run" and a RunResult.
    """

    def __init__(self, service: FolderRules, on_event: Callable[[str, Any], None] | None = None,
                 clock: Callable[[], float] = time.monotonic):
        self.service = service
        self._emit = on_event or (lambda _kind, _payload: None)
        self._clock = clock
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._watched: dict[str, _Watched] = {}
        self._document: dict[str, Any] | None = None
        self._stamp: Any = None
        self._lock = _WatchLock(f"{service.store.path}.watching")

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if not self.running:
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, name="folder-rules", daemon=True)
            self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout)

    def poke(self) -> None:
        """Check for changed rules now instead of at the next round."""
        self._wake.set()

    def status(self) -> dict[str, str]:
        return {key: item.status for key, item in list(self._watched.items())}

    def _loop(self) -> None:
        try:
            told = False
            while not self._lock.acquire():
                if not told:
                    self._emit("status", ("", "Another copy of UniFile is already watching."))
                    told = True
                if self._stop.wait(POLL_SECONDS):
                    return
            self._watch()
        finally:
            self._lock.release()

    def _watch(self) -> None:
        try:
            self.service.activity.prune()
        except Exception as exc:  # old history must not stop today's sorting
            self._emit("status", ("", f"Old history couldn't be cleaned up: {exc}"))
        while not self._stop.is_set():
            pause = POLL_SECONDS
            try:
                pause = self.tick()
            except Exception as exc:  # a watcher that dies quietly is worse than one that says so
                self._emit("status", ("", f"Watching ran into a problem: {exc}"))
            self._wake.wait(max(0.2, pause))
            self._wake.clear()

    def tick(self) -> float:
        """Do one round and return the number of seconds until the next one."""
        stamp = self.service.store.stamp()
        if self._document is None or stamp != self._stamp:
            self._document, self._stamp = self.service.document(), stamp
            for item in self._watched.values():  # rules may have changed, so look at everything again
                item.next_poll = item.next_full = 0.0
                item.baseline_known = False
                item.retry.clear()
            for ruleset in self._document["sets"]:
                if not (ruleset["watch"] and ruleset["new_only"]):
                    self.service.activity.clear_baseline(ruleset["id"])
        document = self._document
        active = {} if document["paused"] else {
            item["id"]: item for item in document["sets"] if item["enabled"] and item["watch"]}
        for set_id in set(self._watched) - set(active):
            del self._watched[set_id]
        for set_id, ruleset in active.items():
            if self._stop.is_set():
                break
            watched = self._watched.setdefault(set_id, _Watched())
            if self._clock() >= watched.next_poll:
                began = self._clock()
                self._check(ruleset, watched, document)
                took = self._clock() - began
                watched.next_poll = self._clock() + min(SLOWEST_POLL, max(POLL_SECONDS, took * 20))
        waits = [item.next_poll - self._clock() for item in self._watched.values()]
        return min(waits, default=POLL_SECONDS)

    def _set_status(self, ruleset: dict[str, Any], watched: _Watched, text: str) -> None:
        if text != watched.status:
            watched.status = text
            self._emit("status", (ruleset["id"], text))

    def _check(self, ruleset: dict[str, Any], watched: _Watched, document: dict[str, Any]) -> None:
        now = self._clock()
        others = [item["folder"] for item in document["sets"] if item["enabled"]]
        try:
            files = scan_files(ruleset, other_roots=others, cancel=self._stop.is_set)
        except OSError:
            self._set_status(ruleset, watched, "The folder isn't available right now.")
            return
        if self._stop.is_set():
            return
        if ruleset["new_only"] and not watched.baseline_known:
            if not self.service.activity.has_baseline(ruleset):
                self.service.activity.set_baseline(ruleset, files)
            watched.baseline_known = True
        signatures = {path: (info.st_size, info.st_mtime_ns) for path, info in files}
        watched.seen = {path: watched.seen[path] if watched.seen.get(path, ((), 0))[0] == signature else (signature, now)
                        for path, signature in signatures.items()}
        for memory in (watched.done, watched.retry):
            for path in [path for path in memory if path not in signatures]:
                del memory[path]
        full = now >= watched.next_full
        ready = []
        for path, info in files:
            signature, since = watched.seen[path]
            settled = now - since >= ruleset["settle"]
            due = full or watched.done.get(path) != signature
            if path in watched.retry:
                due = now >= watched.retry[path][0]
            if settled and due:
                ready.append((path, info))
        if full:  # files that are still changing get their turn once they settle
            watched.next_full = now + ruleset["interval"] * 60 if ruleset["interval"] else float("inf")
        if not ready:
            if not watched.status:
                self._set_status(ruleset, watched, "Watching")
            return
        plan, result = self.service.organize(ruleset, document, trigger=AUTO, files=ready, cancel=self._stop.is_set)
        if plan.problems:
            self._set_status(ruleset, watched, f"Not running: {plan.problems[0].message}")
        else:
            stuck = sum(item.status == "blocked" for item in plan.files) + len(result.failed)
            notes = [f"{len(result.busy)} in use, will try again."] if result.busy else []
            notes += [f"{stuck} {'needs' if stuck == 1 else 'need'} a look, see Preview."] if stuck else []
            self._set_status(ruleset, watched, " ".join(["Watching.", *notes]) if notes else "Watching")
        failed = {path for path, _message in result.failed}
        again = {item.path for item in plan.files if item.status == "busy"} | set(result.busy) | set(result.changed)
        for path, _info in ready:
            if path in failed:
                watched.retry[path] = (now + FAILED_RETRY, RETRY_SECONDS / 2)
            elif path in again:
                delay = min(SLOWEST_RETRY, watched.retry.get(path, (0, RETRY_SECONDS / 2))[1] * 2)
                watched.retry[path] = (now + delay, delay)
            else:
                watched.retry.pop(path, None)
            watched.done[path] = signatures[path]
        if result.done or result.failed:
            self._emit("run", result)
