"""UniFile -- folder rules: the operations that start a program or make a shortcut.

Moving, copying and recycling come from ``unifile.fileops``, which never overwrites a file.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys

from unifile.fileops import (  # the runner and planner reach these through this module
    TEMP_SUFFIX,
    FileBusy,
    NameTaken,
    StepError,
    _recycle_problem,
    copy_file,
    make_folders,
    move_file,
    recycle,
    restore_recycled,
)
from unifile.folder_rules.facts import RUNNABLE, split_name

RUN_TIMEOUT = 300
_WINDOWS = os.name == "nt"
_BATCH_UNSAFE = re.compile(r'[%"&|<>^!()\r\n]')

__all__ = [
    "TEMP_SUFFIX", "FileBusy", "NameTaken", "StepError", "_recycle_problem", "copy_file", "make_folders",
    "move_file", "open_file", "print_file", "recycle", "restore_recycled", "run_program", "shortcut", "split_arguments",
]


def shortcut(target: str, link: str) -> None:
    from PyQt6.QtCore import QFile
    if os.path.lexists(link):
        raise NameTaken("A shortcut with that name is already there.")
    if not QFile.link(target, link):
        raise StepError("The shortcut couldn't be created.")


def _launch(path: str, verb: str) -> None:
    try:
        if _WINDOWS:
            os.startfile(path, verb)
        elif verb == "print":
            subprocess.Popen(["lp", path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", path],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as exc:
        raise StepError(f"No program is set up to {verb} this kind of file.") from exc


def open_file(path: str) -> None:
    if split_name(path)[1].lower() in RUNNABLE:
        raise StepError("Programs, scripts and shortcuts are never opened by a rule.")
    _launch(path, "open")


def print_file(path: str) -> None:
    if split_name(path)[1].lower() in RUNNABLE:
        raise StepError("This kind of file can't be printed by a rule.")
    _launch(path, "print")


def split_arguments(text: str) -> list[str]:
    """Split a command line. Quotes group words, and a {token} is never split."""
    return [part.replace('"', "") for part in re.findall(r'(?:"[^"]*"|\{[^{}]*\}|[^\s"])+', text)]


def run_program(program: str, arguments: list[str]) -> None:
    """Run a program without a shell or a window and wait for it to finish."""
    resolved = program if os.path.isabs(program) else shutil.which(program)
    if not resolved or not os.path.isfile(resolved):
        raise StepError(f"The program wasn't found: {program}")
    if _WINDOWS and resolved.lower().endswith((".bat", ".cmd")) and any(map(_BATCH_UNSAFE.search, arguments)):
        # Batch files re-read their arguments as commands, and file names come from outside.
        raise StepError("This file name has characters that aren't safe to pass to a batch file.")
    try:
        done = subprocess.run(
            [resolved, *arguments], cwd=os.path.dirname(resolved), stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=RUN_TIMEOUT, check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired:
        raise StepError(f"{os.path.basename(resolved)} didn't finish in {RUN_TIMEOUT // 60} minutes.") from None
    except OSError as exc:
        raise StepError(f"{os.path.basename(resolved)} couldn't be started: {exc.strerror or exc}") from exc
    if done.returncode:
        raise StepError(f"{os.path.basename(resolved)} ended with error code {done.returncode}.")
