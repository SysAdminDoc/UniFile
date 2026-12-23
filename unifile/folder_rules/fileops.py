"""UniFile -- folder rules: the operations that start a program, make a shortcut or use an archive.

Moving, copying and recycling come from ``unifile.fileops``, which never overwrites a file.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import zipfile
import zlib
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, ExitStack, contextmanager
from functools import lru_cache

from unifile import archive_indexer
from unifile.cloud_storage import is_placeholder_file
from unifile.fileops import (  # the runner and planner reach these through this module
    TEMP_SUFFIX,
    FileBusy,
    NameTaken,
    StepError,
    _Leaving,
    _raise_readable,
    _recycle_problem,
    copy_file,
    free_name,
    is_link,
    make_folders,
    move_file,
    move_folder,
    recycle,
    restore_recycled,
    same_content,
    stamp,
)
from unifile.folder_rules.facts import RUNNABLE, split_name

RUN_TIMEOUT = 300
_WINDOWS = os.name == "nt"
_BATCH_UNSAFE = re.compile(r'[%"&|<>^!()\r\n]')
_MOUNTED = re.compile(r"/Volumes/[^/]+|(?:/run)?/media/[^/]+/[^/]+")

__all__ = [
    "TEMP_SUFFIX", "FileBusy", "NameTaken", "StepError", "_raise_readable", "_recycle_problem", "compress",
    "copy_file", "drive_of", "free_name", "is_link", "make_folders", "missing_drive", "move_file", "move_folder",
    "open_file", "print_file", "recycle", "restore_recycled", "run_program", "same_content", "shortcut", "split_arguments", "unpacked", "zip_holds",
]


def drive_of(path: str) -> str:
    """Return the drive, network share or place in /media or /Volumes that *path* is on, if it has one."""
    mounted = _MOUNTED.match(path)
    return os.path.splitdrive(path)[0] or (mounted.group() if mounted else "")


def missing_drive(path: str) -> str:
    """Return the drive of *path* when it isn't connected, or an empty string."""
    drive = drive_of(path)
    return drive if drive and not os.path.exists(drive + os.sep) else ""


def shortcut(target: str, link: str) -> None:
    from PyQt6.QtCore import QFile
    if os.path.lexists(link):
        raise NameTaken("A shortcut with that name is already there.")
    if not QFile.link(target, link):
        raise StepError("The shortcut couldn't be created.")


@contextmanager
def _made_from(source: str, make: Callable[..., AbstractContextManager[str]]) -> Iterator[str]:
    """Make something from a file out of sight, and turn what goes wrong into words."""
    if is_placeholder_file(source):
        raise StepError("It's only in the cloud, and opening it would download it.")
    root = archive_indexer.archive_temp_root()
    if _WINDOWS:
        root = "\\\\?\\" + os.path.abspath(root)  # an archive can hold longer paths than Windows normally takes
    with ExitStack() as cleanup:
        try:
            with _Leaving(source):  # Windows lets nobody write to it while it's being read
                before = stamp(source)
                made = cleanup.enter_context(make(source, temp_root=root))
                changed = stamp(source) != before
        except archive_indexer.ArchiveExtractionError as exc:
            raise StepError(f"{exc}.") from exc
        except Exception as exc:  # every archive format has errors of its own
            if isinstance(exc, OSError) and exc.errno:
                _raise_readable(exc, source)
            raise StepError(f"The archive couldn't be read. It may be damaged or need a password ({exc}).") from exc
        if changed:
            raise StepError("The file changed while it was being read, so it was left alone.")
        yield made


def compress(src: str, dst: str) -> None:
    """Put a file into a new ZIP at *dst*, which must be free and in a folder that exists."""
    with _made_from(src, archive_indexer.compressed_file) as made:
        move_file(made, dst)


def zip_holds(archive: str, source: str, name: str, *, read_again: bool = False) -> bool:
    """Return whether a ZIP holds only the file *source*, under this name and readable to its last byte.

    An earlier answer counts while both files look the same, unless they have to be *read again*.
    """
    holds = _zip_holds.__wrapped__ if read_again else _zip_holds
    try:
        return not is_placeholder_file(archive) and holds(archive, stamp(archive), source, stamp(source), name)
    except (OSError, RuntimeError, ValueError, EOFError, zlib.error, zipfile.BadZipFile):
        return False


@lru_cache(maxsize=4096)  # a watched folder asks again at every check
def _zip_holds(archive: str, _archive_stamp: object, source: str, _source_stamp: object, name: str) -> bool:
    with zipfile.ZipFile(archive) as packed:
        members = packed.infolist()
        if [(member.filename, member.file_size) for member in members] != [(name, os.path.getsize(source))]:
            return False
        with packed.open(members[0]) as inside, open(source, "rb") as outside:
            while block := inside.read(1 << 20):
                if block != outside.read(1 << 20):
                    return False
            return not outside.read(1)


def unpacked(archive: str) -> AbstractContextManager[str]:
    """Extract an archive and yield the private folder with its content, which is removed afterwards."""
    return _made_from(archive, archive_indexer.extracted_archive)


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
