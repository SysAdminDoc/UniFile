"""UniFile -- folder rules: carry out a plan, undo it, and put a saved layout back."""
from __future__ import annotations

import os
import sqlite3
from collections import Counter
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field

from unifile.config import is_protected
from unifile.folder_rules import fileops
from unifile.folder_rules.activity import Activity, path_key
from unifile.folder_rules.planner import MAX_PATH, FilePlan, FolderPlan, Step, scan_files

MAX_HOPS = 6
AUTO = "watching"


@dataclass
class RunResult:
    set_id: str
    name: str
    run_id: int | None = None
    done: int = 0
    actions: int = 0
    failed: list[tuple[str, str]] = field(default_factory=list)
    busy: list[str] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)
    waiting: list[tuple[str, str]] = field(default_factory=list)  # (file, drive that went away)
    notices: list[str] = field(default_factory=list)
    held: int = 0  # files of a run that waits for an answer instead of starting

    def summary(self) -> str:
        """Describe the run in one line."""
        if not (self.done or self.failed or self.busy or self.changed or self.waiting):
            return f"{self.name}: nothing to do."
        parts = [f"{self.done} {'file' if self.done == 1 else 'files'} organized"]
        if self.failed:
            parts.append(f"{len(self.failed)} failed")
        if self.busy:
            parts.append(f"{len(self.busy)} in use")
        if self.changed:
            parts.append(f"{len(self.changed)} changed since the preview")
        parts += [f"{files} waiting for {drive} to come back" for drive, files in Counter(d for _path, d in self.waiting).items()]
        return f"{self.name}: {', '.join(parts)}."


@dataclass
class UndoResult:
    restored: int = 0
    problems: list[str] = field(default_factory=list)

    def summary(self) -> str:
        text = f"{self.restored} {'change' if self.restored == 1 else 'changes'} undone."
        if self.problems:
            more = f" ({len(self.problems) - 1} more in the same run)" if len(self.problems) > 1 else ""
            text += f" {self.problems[0]}{more}"
        return text


class _Changed(fileops.StepError):
    """A file isn't what it was when the plan was made, so nothing more happens to it for now."""


def _unchanged(plan: FilePlan) -> bool:
    try:
        info = os.lstat(plan.path)
    except OSError:
        return False
    return (info.st_size, info.st_mtime_ns) == (plan.size, plan.mtime)


def _check_same(path: str, size: int, mtime: int, *, moved: bool = False) -> None:
    """Refuse to recycle a file that was written to since the plan. Some drives round the date of a moved one."""
    with suppress(OSError):  # one that's gone gets a message of its own
        info = os.lstat(path)
        if info.st_size != size or abs(info.st_mtime_ns - mtime) > (2_000_000_000 if moved else 0):
            raise _Changed("The file changed in the meantime, so it was kept.")


def _perform(step: Step) -> str:
    """Do one step and return a note for the log."""
    if step.op == "move":
        fileops.move_file(step.src, step.dst)
    elif step.op == "copy":
        fileops.copy_file(step.src, step.dst)
    elif step.op == "recycle":
        fileops.recycle(step.src)
    elif step.op == "compress":
        fileops.compress(step.src, step.dst)
    elif step.op == "shortcut":
        fileops.shortcut(step.src, step.dst)
    elif step.op == "open":
        fileops.open_file(step.src)
    elif step.op == "print":
        fileops.print_file(step.src)
    elif step.op == "run":
        fileops.run_program(step.text, step.args)
    return step.text


def _already_there(new: str, old: str) -> bool:
    try:
        return os.path.isfile(old) and not fileops.is_placeholder_file(old) and fileops.same_content(new, old)
    except OSError:
        return False


def _extract(step: Step, activity: Activity, result: RunResult, origin: str) -> str:
    """Put the content of an archive into a folder, all of it or nothing. Returns a note for the log."""
    names = {"origin": origin, "rule": step.rule, "rule_key": step.rule_key}
    made: dict[str, int | None] = {}
    placed: list[tuple[int, str, str, os.stat_result]] = []
    there = 0

    def fail(exc: OSError) -> None:
        raise exc

    with fileops.unpacked(step.src) as staged:
        try:
            for parent, _folders, files in os.walk(staged, onerror=fail):
                folder = os.path.normpath(os.path.join(step.dst, os.path.relpath(parent, staged)))
                if os.path.isdir(folder) and is_protected(folder):
                    raise fileops.StepError(f"Files would go into a protected location: {folder}")
                new_folders = fileops.make_folders(folder)
                made.update(dict.fromkeys(new_folders))
                for new in new_folders:
                    made[new] = activity.add_step(result.run_id, op="mkdir", src=new, status="done", **names)
                for name in sorted(files):
                    new, wanted = os.path.join(parent, name), os.path.join(folder, name)
                    if _already_there(new, wanted):
                        there += 1
                        continue
                    path = fileops.free_name(wanted)
                    if os.name == "nt" and len(path) > MAX_PATH:
                        raise fileops.StepError("The new path would be longer than Windows allows.")
                    info = os.stat(new)
                    placed.append((activity.add_step(result.run_id, op="unpack", src=step.src, dst=path,
                                                     size=info.st_size, mtime=info.st_mtime_ns, **names),
                                   new, path, info))
                    fileops.move_file(new, path)
                    activity.finish_step(placed[-1][0], "done")
        except (OSError, sqlite3.Error, fileops.StepError) as exc:
            for step_id, new, path, _info in reversed(placed):
                with suppress(fileops.StepError, sqlite3.Error):  # it stays in the log, so undo can still take it away
                    if not os.path.lexists(new):
                        fileops.move_file(path, new)
                    activity.drop_step(step_id)
            for folder in reversed(made):
                _remove_if_empty(folder)
                if made[folder] is not None and not os.path.isdir(folder):
                    with suppress(sqlite3.Error):
                        activity.drop_step(made[folder])
            if isinstance(exc, OSError):
                fileops._raise_readable(exc, step.src)
            raise
    for _step_id, _new, path, info in placed:
        activity.add_hop(step.src, path)
        activity.mark_handled(result.set_id, path, [step.rule_key], info.st_size, info.st_mtime_ns)
    note = f"{len(placed)} {'file' if len(placed) == 1 else 'files'} extracted."
    return f"{note} {there} {'was' if there == 1 else 'were'} there already." if there else note


def run_plan(plan: FolderPlan, activity: Activity, *, trigger: str = "you", only: set[str] | None = None,
             progress: Callable[[int, int], None] | None = None,
             cancel: Callable[[], bool] | None = None) -> RunResult:
    """Carry out the ready files of *plan*. ``only`` limits it to the chosen paths."""
    ruleset = plan.ruleset
    result = RunResult(ruleset["id"], ruleset["name"])
    chosen = [item for item in plan.ready if only is None or item.path in only]
    if not chosen:
        return result
    result.run_id = activity.begin_run(ruleset, trigger)
    for index, item in enumerate(chosen):
        if cancel and cancel():
            break
        if progress:
            progress(index, len(chosen))
        if _unchanged(item):
            _run_file(item, activity, result, trigger)
        else:
            result.changed.append(item.path)
    if progress:
        progress(len(chosen), len(chosen))
    activity.drop_empty_run(result.run_id)
    return result


def _run_file(item: FilePlan, activity: Activity, result: RunResult, trigger: str) -> None:
    run_id = result.run_id
    final: str | None = item.path
    size, mtime = item.size, item.mtime
    context = {"origin": item.path, "size": item.size, "mtime": item.mtime}
    if trigger == AUTO and activity.hops(item.path) >= MAX_HOPS:
        message = "Stopped: rules keep sending this file around in a circle."
        first = item.steps[0]
        activity.add_step(run_id, rule=first.rule, rule_key=first.rule_key, op=first.op, src=first.src,
                          dst=first.dst, status="failed", message=message, **context)
        activity.mark_handled(result.set_id, item.path, item.rule_keys, item.size, item.mtime)
        result.failed.append((item.path, message))
        return
    for step in item.steps:
        names = {"rule": step.rule, "rule_key": step.rule_key}
        step_id = None
        try:
            if step.dst and step.op != "extract":
                for folder in fileops.make_folders(os.path.dirname(step.dst)):
                    activity.add_step(run_id, op="mkdir", src=folder, status="done", **names, **context)
            if step.op == "recycle":  # what was copied or packed before is only a copy of what was there then
                _check_same(step.src, size, mtime, moved=step.src != item.path)
            if step.replace and os.path.lexists(step.dst):
                _check_same(step.dst, step.old_size, step.old_mtime)
                old = os.lstat(step.dst)  # undo looks for this file in the Recycle Bin, not for the new one
                step_id = activity.add_step(run_id, op="recycle", src=step.dst, origin=item.path, size=old.st_size,
                                            mtime=old.st_mtime_ns, **names)
                fileops.recycle(step.dst)
                activity.finish_step(step_id, "done", "Replaced by a newer file with the same name.")
            # Logged before it happens, so a crash never leaves a move without a trace.
            step_id = activity.add_step(run_id, op=step.op, src=step.src, dst=step.dst, **names, **context)
            note = _extract(step, activity, result, item.path) if step.op == "extract" else _perform(step)
        except fileops.StepError as exc:
            # A file that moved already isn't in the folder any more, so it can't wait there.
            away = fileops.missing_drive(step.dst) if step.dst and final == item.path else ""
            if away or isinstance(exc, (fileops.FileBusy, _Changed)):
                activity.drop_step(step_id)
                if away:
                    result.waiting.append((item.path, away))
                elif isinstance(exc, _Changed):
                    result.changed.append(item.path)
                else:
                    result.busy.append(item.path)
            else:
                if step_id is None:
                    step_id = activity.add_step(run_id, op=step.op, src=step.src, dst=step.dst, **names, **context)
                activity.finish_step(step_id, "failed", str(exc))
                result.failed.append((item.path, str(exc)))
            if final and final != item.path:
                activity.mark_handled(result.set_id, final, item.rule_keys, item.size, item.mtime)
            return
        activity.finish_step(step_id, "done", note)
        result.actions += 1
        if step.op == "move":
            activity.add_hop(step.src, step.dst)
            final = step.dst
        elif step.op == "copy":
            activity.add_hop(step.src, step.dst)
            activity.mark_handled(result.set_id, step.dst, [step.rule_key], item.size, item.mtime)
        elif step.op in ("shortcut", "compress"):
            try:
                info = os.lstat(step.dst)
                activity.mark_handled(result.set_id, step.dst, [step.rule_key], info.st_size, info.st_mtime_ns)
                if step.op == "compress":
                    activity.made(step_id, info.st_size, info.st_mtime_ns)
                    activity.add_hop(step.src, step.dst)
            except OSError:
                pass
        elif step.op == "recycle":
            final = None
        elif step.op == "notify":
            result.notices.append(step.text)
        elif step.op == "run":
            with suppress(OSError):  # what the program did to the file is part of the rule
                info = os.lstat(step.src)
                size, mtime = info.st_size, info.st_mtime_ns
    if final:
        activity.mark_handled(result.set_id, final, item.rule_keys, item.size, item.mtime)
    result.done += 1


def undo_run(activity: Activity, run_id: int, origins: set[str] | None = None) -> UndoResult:
    """Undo a run, last action first. ``origins`` limits it to files with those starting paths."""
    result = UndoResult()
    run = activity.run_info(run_id)
    if run is None:
        return result
    steps = activity.steps(run_id=run_id, limit=1_000_000)
    keys: dict[str, set[str]] = {}
    for step in steps:
        keys.setdefault(step["origin"], set()).add(step["rule_key"])

    def leave_alone(step: dict) -> None:
        # Without this the watcher would sort the file again straight away.
        activity.mark_handled(run["set_id"], step["src"], keys[step["origin"]] if step["src"] == step["origin"]
                              else [step["rule_key"]], step["size"], step["mtime"])

    lost: set[str] = set()  # files that couldn't be brought back
    taken = kept = 0  # what an archive put here comes before its own "extract" step
    for step in steps:
        if step["status"] not in ("done", "started") or (origins is not None and step["origin"] not in origins):
            continue
        name = os.path.basename(step["dst"] if step["op"] == "unpack" else step["src"])
        if step["origin"] in lost and step["op"] in ("copy", "compress", "extract", "unpack"):
            if step["op"] != "unpack":
                result.problems.append(f"{name}: it couldn't be brought back, so what was made from it was kept.")
            continue
        try:
            if step["op"] == "move":
                _undo_move(step["src"], step["dst"])
                leave_alone(step)
            elif step["op"] in ("copy", "compress"):
                _undo_copy(step)
            elif step["op"] == "unpack":
                _undo_copy(step)
                activity.finish_step(step["id"], "undone")
                taken += 1
                continue
            elif step["op"] == "extract":
                all_kept = kept and not taken
                taken = kept = 0
                if all_kept:
                    continue
            elif step["op"] == "shortcut":
                fileops.recycle(step["dst"])
            elif step["op"] == "mkdir":
                if origins is None:
                    _remove_if_empty(step["src"])
                continue
            elif step["op"] == "recycle":
                if os.path.lexists(step["src"]):
                    raise fileops.StepError("another file is in its old place now.")
                fileops.restore_recycled(step["src"], size=step["size"], mtime_ns=step["mtime"])
                leave_alone(step)
            else:
                continue
        except fileops.StepError as exc:
            if step["op"] == "recycle" and (step["status"] == "done" or not os.path.lexists(step["src"])):
                lost.add(step["origin"])
            if step["status"] == "done":  # a "started" step may never have happened
                kept += step["op"] == "unpack"
                result.problems.append(f"{name}: {exc}")
            continue
        activity.finish_step(step["id"], "undone")
        result.restored += 1
    return result


def _undo_move(src: str, dst: str) -> None:
    if not os.path.isfile(dst):
        raise fileops.StepError("it isn't where the rule put it any more.")
    if os.path.lexists(src) and path_key(src) != path_key(dst):
        raise fileops.StepError("another file is in its old place now.")
    fileops.make_folders(os.path.dirname(src))
    fileops.move_file(dst, src)


def _undo_copy(step: dict) -> None:
    try:
        info = os.stat(step["dst"])
    except OSError:
        raise fileops.StepError("the copy is already gone.") from None
    if info.st_size != step["size"] or abs(info.st_mtime_ns - step["mtime"]) > 2_000_000_000:
        raise fileops.StepError("the copy was changed, so it was kept.")
    fileops.recycle(step["dst"])


def _remove_if_empty(folder: str) -> None:
    try:
        os.rmdir(folder)  # only ever succeeds on an empty folder
    except OSError:
        pass


def save_layout(activity: Activity, ruleset: dict) -> int:
    """Remember where every file in the folder is. Returns how many were recorded."""
    root = os.path.normpath(ruleset["folder"])
    files = [[os.path.relpath(path, root), info.st_size, info.st_mtime_ns, str(info.st_dev), str(info.st_ino)]
             for path, info in scan_files({**ruleset, "subfolders": True})]
    activity.add_layout(ruleset["id"], root, files)
    return len(files)


def restore_layout(activity: Activity, ruleset: dict, layout: dict) -> UndoResult:
    """Move files back to where a saved layout had them. Newer files stay put."""
    result = UndoResult()
    root = layout["folder"]
    moved = dict(activity.moves_after(layout["last_step"]))
    now_at = {(str(info.st_dev), str(info.st_ino)): path
              for path, info in scan_files({**ruleset, "folder": root, "subfolders": True})}
    for relative, size, mtime, device, inode in layout["files"]:
        wanted = os.path.join(root, relative)
        if os.path.lexists(wanted):
            continue
        current = now_at.get((device, inode))
        if current is None:  # it left the folder, so follow the log
            current, seen = wanted, set()
            while current in moved and current not in seen:
                seen.add(current)
                current = moved[current]
        try:
            _undo_move(wanted, current)
        except fileops.StepError as exc:
            result.problems.append(f"{relative}: {exc}")
            continue
        activity.mark_handled(ruleset["id"], wanted, _every_key(ruleset), size, mtime)
        result.restored += 1
    return result


def _every_key(ruleset: dict) -> list[str]:
    from unifile.folder_rules.model import rule_fingerprint
    return [rule_fingerprint(rule) for rule in ruleset["rules"]] + ["unmatched-here", "unmatched-library"]
