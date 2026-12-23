"""UniFile -- folder rules: one place for the window, the watcher and the command line."""
from __future__ import annotations

import os
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterable
from contextlib import suppress
from dataclasses import asdict, dataclass
from typing import Any

from unifile.fileops import ProcessLock
from unifile.folder_rules.activity import Activity, path_key
from unifile.folder_rules.fileops import missing_drive
from unifile.folder_rules.model import RuleStore, rules_key
from unifile.folder_rules.planner import (
    FileEntry,
    FilePlan,
    FolderPlan,
    Step,
    files_there,
    plan_folder,
    scan_files,
)
from unifile.folder_rules.runner import (
    AUTO,
    RunResult,
    UndoResult,
    restore_layout,
    run_plan,
    save_layout,
    undo_run,
)
from unifile.folder_rules.shared import written_out

POLL_SECONDS = 3.0
SLOWEST_POLL = 300.0
RETRY_SECONDS = 30.0
SLOWEST_RETRY = 900.0
FAILED_RETRY = 6 * 3600.0  # a failure is logged each time, so don't repeat it all day


@dataclass
class HeldRun:
    """An automatic run that would change more files than the folder's limit."""
    set_id: str
    at: float
    plan: FolderPlan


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
        return plan_folder(ruleset, document["tags"], activity=self.activity, redo=redo, files=files, shared=document,
                           other_roots=[item["folder"] for item in document["sets"] if item["enabled"]], cancel=cancel)

    def apply(self, plan: FolderPlan, *, trigger: str = "you", only: set[str] | None = None,
              progress: Callable[[int, int], None] | None = None,
              cancel: Callable[[], bool] | None = None) -> RunResult:
        with self._busy:
            return run_plan(plan, self.activity, trigger=trigger, only=only, progress=progress, cancel=cancel)

    def organize(self, ruleset: dict[str, Any], document: dict[str, Any] | None = None, *, trigger: str = "you",
                 redo: bool = False, files: list[FileEntry] | None = None, held: Iterable[FileEntry] = (),
                 cancel: Callable[[], bool] | None = None) -> tuple[FolderPlan, RunResult]:
        """Plan and run. An automatic run over the folder's limit is kept for an answer instead.

        ``held`` are the files that wait for one already. They join the new plan, so
        there's one question and no two files are sent to the same name.
        """
        with self._busy:
            document = document or self.document()
            if trigger == AUTO and files is not None:  # they may have moved while this waited for its turn
                files = _still_there(files)
            plan = self.preview(ruleset, document, redo=redo, files=files, cancel=cancel)
            if trigger != AUTO or not 0 < ruleset["limit"] < len(plan.ready):
                return plan, self.apply(plan, trigger=trigger, cancel=cancel)
            held = _still_there(held)
            if held:
                plan = self.preview(ruleset, document, redo=redo, files=[*(files or ()), *held], cancel=cancel)
            self._hold(plan, ruleset, document, cancel)
            return plan, RunResult(ruleset["id"], ruleset["name"], held=len(plan.ready))

    # Runs that wait for an answer --------------------------------------------
    def _hold(self, plan: FolderPlan, ruleset: dict[str, Any], document: dict[str, Any],
              cancel: Callable[[], bool] | None) -> None:
        if cancel and cancel():
            return  # the plan stopped halfway
        if plan.ready:
            self.activity.hold(ruleset["id"], rules_key(ruleset, document), {
                "set": {key: ruleset[key] for key in ("id", "name", "folder", "limit")},
                "files": [asdict(item) for item in plan.ready]})
        else:
            self.activity.drop_held(ruleset["id"])

    def plan_held_again(self, ruleset: dict[str, Any], document: dict[str, Any], files: list[FileEntry],
                        cancel: Callable[[], bool] | None = None) -> None:
        """Refresh a held plan after some of its files changed. *files* are the ones still there."""
        with self._busy:
            if self.activity.held_state(ruleset["id"]):  # not answered while this waited for its turn
                plan = self.preview(ruleset, document, files=_still_there(files), cancel=cancel)
                self._hold(plan, ruleset, document, cancel)

    def held_runs(self) -> list[HeldRun]:
        return [HeldRun(set_id, at, FolderPlan(run["set"], [
            FilePlan(**{**item, "steps": [Step(**step) for step in item["steps"]]}) for item in run["files"]]))
                for set_id, at, run in self.activity.held()]

    def answer_held(self, held: HeldRun, run: bool) -> RunResult | None:
        """Carry out a held run exactly as it was shown, or skip it.

        Skipped files count as handled until they or the rules change. Returns None when
        the plan was answered, or it or the rules changed since it was shown, and then nothing happens.
        """
        with self._busy:
            state = self.activity.held_state(held.set_id)
            if state is None or state[0] != held.at:
                return None
            document = self.document()
            ruleset = next((item for item in document["sets"] if item["id"] == held.set_id), None)
            if ruleset is None:
                self.activity.drop_held(held.set_id)
                return None
            if state[1] != rules_key(ruleset, document):  # saved a moment ago, before the watcher saw it
                self.plan_held_again(ruleset, document, _look_up(item.path for item in held.plan.files))
                return None
            if not run:
                for item in held.plan.files:
                    self.activity.mark_handled(held.set_id, item.path, item.rule_keys, item.size, item.mtime)
            if not self.activity.drop_held(held.set_id, held.at):
                return None
            return self.apply(held.plan) if run else RunResult(held.set_id, held.plan.ruleset["name"])

    def undo(self, run_id: int | None = None, origins: set[str] | None = None) -> UndoResult:
        with self._busy:
            run_id = self.activity.last_undoable_run() if run_id is None else run_id
            return UndoResult() if run_id is None else undo_run(self.activity, run_id, origins)

    def save_layout(self, ruleset: dict[str, Any]) -> int:
        with self._busy:
            return save_layout(self.activity, ruleset)

    def restore_layout(self, ruleset: dict[str, Any], layout: dict[str, Any]) -> UndoResult:
        with self._busy:
            return restore_layout(self.activity, written_out(ruleset, self.document()), layout)


def _still_there(files: Iterable[FileEntry]) -> list[FileEntry]:
    return [entry for entry in files if os.path.lexists(entry[0])]


def _look_up(paths: Iterable[str]) -> list[FileEntry]:
    found = []
    for path in paths:
        with suppress(OSError):
            found.append((path, os.lstat(path)))
    return found


class _Watched:
    """What the watcher remembers about one folder between checks."""

    def __init__(self) -> None:
        self.seen: dict[str, tuple[tuple[int, int], float]] = {}
        self.along: dict[str, tuple[list[Any], float]] = {}  # the same for all companions of a file together
        self.done: dict[str, tuple[int, int]] = {}
        self.retry: dict[str, tuple[float, float]] = {}
        self.waiting: dict[str, str] = {}  # file -> the drive it needs
        self.waiting_told: Counter[str] | None = None
        self.held: dict[str, tuple[int, int]] = {}  # file -> what it looked like when its run was held
        self.held_at: float | None = None
        self.next_poll = 0.0
        self.next_full = 0.0
        self.baseline_known = False
        self.problem = ""
        self.notes: list[str] = []
        self.status = ""


class FolderWatcher:
    """Check watched folders in a background thread and organize files once they settle.

    Polling works the same on local disks, network shares and removable drives. The
    pause between checks grows with the time a check takes, so big folders stay cheap.
    ``on_event(kind, payload)`` is called from the thread with "status" and
    ``(set_id, text)``, "run" and a RunResult, or "held" and ``(set_id, text)`` when a
    run needs an answer.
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
        self._lock = ProcessLock(f"{service.store.path}.watching")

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
            self.service.activity.forget_waits(
                item["id"] for item in self._document["sets"] if item["enabled"] and item["watch"])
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

    def _tell(self, ruleset: dict[str, Any], watched: _Watched) -> None:
        """Say what the folder is doing and what it's waiting for."""
        waiting = Counter(watched.waiting.values())
        if waiting != watched.waiting_told:
            self.service.activity.set_waiting(ruleset["id"], waiting)
            watched.waiting_told = waiting
        notes = [f"{files} {'file waits' if files == 1 else 'files wait'} until {drive} is connected."
                 for drive, files in sorted(waiting.items())]
        if watched.held:
            notes.insert(0, f"{len(watched.held)} {'file needs' if len(watched.held) == 1 else 'files need'} "
                            "your OK, see Activity.")
        notes += watched.notes
        self._set_status(ruleset, watched, watched.problem or (" ".join(["Watching.", *notes]) if notes else "Watching"))

    def _follow_hold(self, ruleset: dict[str, Any], watched: _Watched, document: dict[str, Any],
                     files: dict[str, os.stat_result], settled: Callable[[str], bool]) -> None:
        """Keep a run that waits for an answer in step with its files and rules."""
        activity, set_id = self.service.activity, ruleset["id"]
        state = activity.held_state(set_id)
        if state and state[1] != rules_key(ruleset, document):
            activity.drop_held(set_id, state[0])
            state = None
        elif state and state[0] == watched.held_at:
            changed = [path for path, seen in watched.held.items()
                       if path not in files or watched.seen[path][0] != seen]
            if changed and all(path not in files or settled(path) for path in changed):
                self.service.plan_held_again(ruleset, document, [(path, files[path]) for path in watched.held
                                                                 if path in files], cancel=self._stop.is_set)
                state = activity.held_state(set_id)
        self._remember_hold(set_id, watched, state)

    def _remember_hold(self, set_id: str, watched: _Watched, state: tuple[float, str] | None) -> None:
        at = state[0] if state else None
        if at == watched.held_at:
            return
        held = {item["path"]: (item["size"], item["mtime"])
                for held_id, _at, run in self.service.activity.held() if held_id == set_id for item in run["files"]}
        for path in watched.held.keys() - held.keys():
            watched.done.pop(path, None)  # it got its answer, so see what's left to do
        watched.held, watched.held_at = held, at

    def _check(self, ruleset: dict[str, Any], watched: _Watched, document: dict[str, Any]) -> None:
        now = self._clock()
        others = [item["folder"] for item in document["sets"] if item["enabled"]]
        first = ruleset["new_only"] and not watched.baseline_known and not self.service.activity.has_baseline(ruleset)
        try:
            companions: dict[str, tuple[str, ...]] = {}
            files = scan_files(written_out(ruleset, document), other_roots=others, cancel=self._stop.is_set,
                               companions=companions)
            there = files_there(ruleset) if first and not self._stop.is_set() else []
        except OSError:
            self._set_status(ruleset, watched, "The folder isn't available right now.")
            return
        if self._stop.is_set():
            return
        if first:
            self.service.activity.set_baseline(ruleset, there)
        watched.baseline_known = True
        signatures = {path: (info.st_size, info.st_mtime_ns) for path, info in files}
        watched.seen = {path: watched.seen[path] if watched.seen.get(path, ((), 0))[0] == signature else (signature, now)
                        for path, signature in signatures.items()}
        states = {path: [(name, info.st_size, info.st_mtime_ns) for name, info in _look_up(group)]
                  for path, _info in files if (group := companions.get(path_key(path)))}
        watched.along = {path: watched.along[path] if watched.along.get(path, ([], 0))[0] == state else (state, now)
                         for path, state in states.items()}
        for memory in (watched.done, watched.retry, watched.waiting):
            for path in [path for path in memory if path not in signatures]:
                del memory[path]

        def settled(path: str) -> bool:
            since = max(entry[path][1] for entry in (watched.seen, watched.along) if path in entry)
            return now - since >= ruleset["settle"]

        by_path = dict(files)
        self._follow_hold(ruleset, watched, document, by_path, settled)
        connected = {drive for drive in set(watched.waiting.values()) if not missing_drive(drive)}
        full = now >= watched.next_full
        ready = []
        for path, info in files:
            if path in watched.held:
                continue
            due = full or watched.done.get(path) != signatures[path] or watched.waiting.get(path) in connected
            if path in watched.retry:
                due = now >= watched.retry[path][0]
            if due and settled(path):
                ready.append((path, info))
        if full:  # files that are still changing get their turn once they settle
            watched.next_full = now + ruleset["interval"] * 60 if ruleset["interval"] else float("inf")
        if not ready:
            self._tell(ruleset, watched)
            return
        plan, result = self.service.organize(ruleset, document, trigger=AUTO, files=ready, cancel=self._stop.is_set,
                                             held=[(path, by_path[path]) for path in watched.held if path in by_path])
        watched.problem = f"Not running: {plan.problems[0].message}" if plan.problems else ""
        stuck = sum(item.status == "blocked" for item in plan.files) + len(result.failed)
        watched.notes = [f"{len(result.busy)} in use, will try again."] if result.busy else []
        watched.notes += [f"{stuck} {'needs' if stuck == 1 else 'need'} a look, see Preview."] if stuck else []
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
            watched.waiting.pop(path, None)
        watched.waiting.update({item.path: item.drive for item in plan.files if item.status == "waiting"})
        watched.waiting.update(result.waiting)
        if result.held:
            self._remember_hold(ruleset["id"], watched, self.service.activity.held_state(ruleset["id"]))
        self._tell(ruleset, watched)
        if result.done or result.failed:
            self._emit("run", result)
        if result.held:
            self._emit("held", (ruleset["id"], f"The rules want to change {result.held} files at once. Look at them "
                                               "in Folder Rules under Activity, then choose Run or Skip."))
