"""UniFile -- folder rules: the few operations that touch the disk or start a program.

Nothing here overwrites a file. Moves between drives are copied under a temporary
name, checked, renamed, and only then is the original removed.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import uuid

from unifile.folder_rules.facts import RUNNABLE, split_name

TEMP_SUFFIX = ".unifile-part"
RUN_TIMEOUT = 300
_WINDOWS = os.name == "nt"
_BATCH_UNSAFE = re.compile(r'[%"&|<>^!()\r\n]')


class StepError(Exception):
    """An action failed. The message is shown to the user."""


class FileBusy(StepError):
    """The file is open in another program, so it's worth trying again later."""


class NameTaken(StepError):
    """Something appeared at the destination after the plan was made."""


def _raise_readable(exc: OSError, path: str) -> None:
    if getattr(exc, "winerror", None) in (32, 33):
        raise FileBusy(f"{os.path.basename(path)} is open in another program.") from exc
    if isinstance(exc, FileExistsError):
        raise NameTaken("Another file took that name in the meantime.") from exc
    if isinstance(exc, FileNotFoundError):
        raise StepError("The file isn't there any more.") from exc
    if isinstance(exc, PermissionError):
        raise StepError(f"Windows denied access to {os.path.basename(path)}." if _WINDOWS
                        else f"Access to {os.path.basename(path)} was denied.") from exc
    raise StepError(exc.strerror or str(exc)) from exc


def make_folders(path: str) -> list[str]:
    """Create *path* and return the folders that didn't exist before, outermost first."""
    missing = []
    current = path
    while current and not os.path.isdir(current):
        missing.append(current)
        parent = os.path.dirname(current)
        if parent == current:
            break
        current = parent
    try:
        os.makedirs(path, exist_ok=True)
    except OSError as exc:
        raise StepError(f"Couldn't create the folder {path}: {exc.strerror or exc}") from exc
    return missing[::-1]


def _rename_new(src: str, dst: str) -> None:
    """Rename without ever replacing an existing file."""
    same_file = os.path.normcase(src) == os.path.normcase(dst)  # only the capitals change
    if not same_file and os.path.lexists(dst):
        raise FileExistsError(dst)
    os.rename(src, dst)


def _copy_to_temp(src: str, folder: str) -> str:
    temp = os.path.join(folder, f"~{uuid.uuid4().hex[:12]}{TEMP_SUFFIX}")
    try:
        if _WINDOWS:
            # CopyFileEx keeps attributes, dates and the "downloaded from the
            # internet" mark, which a plain Python copy would lose.
            import ctypes
            from ctypes import wintypes
            copy = ctypes.WinDLL("kernel32", use_last_error=True).CopyFileExW
            copy.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPVOID, wintypes.LPVOID,
                             wintypes.LPVOID, wintypes.DWORD]
            copy.restype = wintypes.BOOL
            if not copy(src, temp, None, None, None, 1):  # COPY_FILE_FAIL_IF_EXISTS
                raise ctypes.WinError(ctypes.get_last_error())
        else:
            shutil.copy2(src, temp)
        if os.path.getsize(temp) != os.path.getsize(src):
            raise StepError("The copy came out a different size, so it was thrown away.")
    except BaseException:
        _discard(temp)
        raise
    return temp


def _discard(path: str) -> None:
    """Remove a temporary file this module created."""
    try:
        os.remove(path)
    except OSError:
        pass


def copy_file(src: str, dst: str) -> None:
    try:
        temp = _copy_to_temp(src, os.path.dirname(dst))
        try:
            _rename_new(temp, dst)
        except OSError:
            _discard(temp)
            raise
    except OSError as exc:
        _raise_readable(exc, src)


def move_file(src: str, dst: str) -> None:
    try:
        if os.stat(src).st_dev == os.stat(os.path.dirname(dst)).st_dev:
            _rename_new(src, dst)
            return
    except OSError as exc:
        _raise_readable(exc, src)
    copy_file(src, dst)
    try:
        os.remove(src)
    except OSError as exc:
        _discard(dst)  # the original is still in place, so take the fresh copy away again
        _raise_readable(exc, src)


def _recycle_problem(path: str) -> str:
    """Explain why Windows would delete *path* for good instead of recycling it.

    Network and most removable drives have no Recycle Bin, and a file larger than
    the bin is deleted outright. Nobody is there to answer a warning, so refuse.
    """
    if not _WINDOWS:
        return ""
    import ctypes
    import winreg
    drive = os.path.splitdrive(os.path.abspath(path))[0] + os.sep
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    if drive.startswith("\\\\") or kernel.GetDriveTypeW(ctypes.c_wchar_p(drive)) != 3:  # DRIVE_FIXED
        return "This drive has no Recycle Bin, so the file was left in place."
    volume = ctypes.create_unicode_buffer(64)
    if not kernel.GetVolumeNameForVolumeMountPointW(ctypes.c_wchar_p(drive), volume, 64):
        return ""
    settings = r"Software\Microsoft\Windows\CurrentVersion\Explorer\BitBucket\Volume"
    identifier = volume.value[volume.value.find("{"):volume.value.find("}") + 1]
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf"{settings}\{identifier}") as key:
            values = {winreg.EnumValue(key, index)[0]: winreg.EnumValue(key, index)[1]
                      for index in range(winreg.QueryInfoKey(key)[1])}
    except OSError:
        return ""
    if values.get("NukeOnDelete"):
        return "The Recycle Bin is switched off for this drive, so the file was left in place."
    if os.path.getsize(path) > values.get("MaxCapacity", float("inf")) * 1024**2:
        return "The file is too big for the Recycle Bin, so it was left in place."
    return ""


def recycle(path: str) -> None:
    """Send a file to the Recycle Bin. Never deletes for good."""
    try:
        from send2trash import send2trash
    except ImportError:
        raise StepError("Send2Trash isn't installed, so nothing was deleted. "
                        "Install it with: pip install send2trash") from None
    if not os.path.lexists(path):
        raise StepError("The file isn't there any more.")
    problem = _recycle_problem(path)
    if problem:
        raise StepError(problem)
    try:
        send2trash(os.path.normpath(path))
    except OSError as exc:
        _raise_readable(exc, path)
    if os.path.lexists(path):
        raise StepError("The Recycle Bin didn't take the file, so it was left in place.")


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
