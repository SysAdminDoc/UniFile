"""UniFile -- the file operations every part of the app shares.

Nothing here overwrites a file. Moves between drives are copied under a temporary
name, checked, renamed, and only then is the original removed. To move something
the user can undo, go through ``unifile.journal``, which calls these.
"""
from __future__ import annotations

import errno
import os
import shutil
import stat
import struct
import uuid
from collections.abc import Container, Iterator
from contextlib import contextmanager
from itertools import count
from typing import Any

TEMP_SUFFIX = ".unifile-part"
_WINDOWS = os.name == "nt"
_CHUNK = 1024 * 1024


class StepError(Exception):
    """An action failed. The message is shown to the user."""


class FileBusy(StepError):
    """The file is open in another program, so it's worth trying again later."""


class NameTaken(StepError):
    """Something appeared at the destination after the plan was made."""


class OtherDrive(StepError):
    """A folder can't be renamed onto another drive. Its files have to be moved one by one."""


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


def path_key(path: str) -> str:
    """Return a form of *path* that is equal for two spellings of the same location."""
    return os.path.normcase(os.path.abspath(path))


def is_link(path: str) -> bool:
    """Return whether *path* is a symbolic link, a junction or a drive mounted as a folder."""
    try:
        info = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(info.st_mode):
        return True
    # Cloud placeholders are reparse points too, but only these two lead somewhere else.
    return getattr(info, "st_reparse_tag", 0) == getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", -1)


def is_folder(path: str) -> bool:
    return os.path.isdir(path) and not is_link(path)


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


def free_name(path: str, taken: Container[str] = (), *, folder: bool = False) -> str:
    """Return *path*, or the first "name (2).ext" that is neither on disk nor in *taken*."""
    if not os.path.lexists(path) and path_key(path) not in taken:
        return path
    base, extension = (path, "") if folder else os.path.splitext(path)
    for number in count(2):
        candidate = f"{base} ({number}){extension}"
        if not os.path.lexists(candidate) and path_key(candidate) not in taken:
            return candidate
    raise AssertionError("unreachable")


def _only_case_differs(src: str, dst: str) -> bool:
    """Return whether *dst* is the same item as *src* under a name with other capitals."""
    if path_key(src) == path_key(dst):
        return True
    if src.casefold() != dst.casefold():
        return False
    try:
        return os.path.samestat(os.lstat(src), os.lstat(dst))
    except OSError:
        return False


def _rename_new(src: str, dst: str) -> None:
    """Rename without ever replacing an existing file."""
    same = _only_case_differs(src, dst)
    if not same and os.path.lexists(dst):
        raise FileExistsError(errno.EEXIST, "File exists", dst)
    if _WINDOWS or same or is_folder(src):
        os.rename(src, dst)  # Windows refuses by itself when the name is taken by now
        return
    # Elsewhere a rename replaces a file that turned up since the check, but a link never does.
    try:
        os.link(src, dst, follow_symlinks=False)
    except FileExistsError:
        raise
    except (OSError, NotImplementedError):  # this drive has no hard links, so hold the name instead
        os.close(os.open(dst, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
        try:
            os.replace(src, dst)
        except OSError:
            _discard(dst)
            raise
        return
    try:
        os.unlink(src)
    except OSError:
        _discard(dst)
        raise


def temp_name(folder: str) -> str:
    """Return a free name for a file that is still being made in *folder*."""
    return os.path.join(folder, f"~{uuid.uuid4().hex[:12]}{TEMP_SUFFIX}")


def _copy_to_temp(src: str, folder: str) -> str:
    temp = temp_name(folder)
    before = os.stat(src)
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
        after = os.stat(src)
        if (after.st_size, after.st_mtime_ns) != (before.st_size, before.st_mtime_ns):
            raise StepError("The file changed while it was being copied, so it was left alone.")
        if os.path.getsize(temp) != after.st_size:
            raise StepError("The copy came out a different size, so it was thrown away.")
    except BaseException:
        _discard(temp)
        raise
    return temp


@contextmanager
def unlocked(path: str, other_name: str = "") -> Iterator[None]:
    """Lift Windows' read-only flag from *path*, which blocks deleting and replacing it, for a moment.

    Hard links share the flag, so give *other_name* when *path* is about to stop being one.
    """
    locked = _WINDOWS and not os.lstat(path).st_mode & stat.S_IWRITE
    if locked:
        os.chmod(path, stat.S_IWRITE)
    try:
        yield
    finally:
        if locked and os.path.lexists(other_name or path):
            os.chmod(other_name or path, stat.S_IREAD)


def _discard(path: str, other_name: str = "") -> None:
    """Remove a temporary file this module created."""
    try:
        with unlocked(path, other_name):
            os.remove(path)
    except OSError:
        pass


def stamp(path: str) -> tuple[int, int]:
    """Return what tells whether a file changed: its size and the time it was last written."""
    info = os.stat(path)
    return info.st_size, info.st_mtime_ns


def make_own(path: str, mtime_ns: int) -> None:
    """Give a copy made from another file its own date back, without that file's write protection."""
    if _WINDOWS:
        os.chmod(path, stat.S_IWRITE)
    os.utime(path, ns=(mtime_ns, mtime_ns))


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


def _crosses_drives(exc: OSError) -> bool:
    return exc.errno == errno.EXDEV or getattr(exc, "winerror", None) == 17


def move_file(src: str, dst: str) -> None:
    """Move a file to *dst*, which must be free and in a folder that exists."""
    try:
        if os.stat(src).st_dev == os.stat(os.path.dirname(dst)).st_dev:
            try:
                _rename_new(src, dst)
                return
            except OSError as exc:
                if not _crosses_drives(exc):
                    raise
    except OSError as exc:
        _raise_readable(exc, src)
    if is_link(src):
        raise StepError("A link can't be moved to another drive.")
    copy_file(src, dst)
    try:
        with unlocked(src):
            os.remove(src)
    except OSError as exc:
        _discard(dst)  # the original is still in place, so take the fresh copy away again
        _raise_readable(exc, src)


def rename_folder(src: str, dst: str) -> None:
    """Move a folder, or a link of any kind, in one step on the drive it's already on."""
    try:
        _rename_new(src, dst)
    except OSError as exc:
        if _crosses_drives(exc):
            raise OtherDrive("The folder is going to another drive.") from exc
        if isinstance(exc, PermissionError) and getattr(exc, "winerror", None) == 5 and is_folder(src):
            raise FileBusy(f"Something in {os.path.basename(src)} is open in another program, "
                           "or Windows denied access to it.") from exc
        _raise_readable(exc, src)


def delete_file(path: str) -> None:
    """Remove a file for good. There is no way back from this one."""
    try:
        os.remove(path)
    except OSError as exc:
        _raise_readable(exc, path)


def same_content(first: str, second: str) -> bool:
    """Compare two files byte by byte, reading both now."""
    if os.path.getsize(first) != os.path.getsize(second):
        return False
    with open(first, "rb") as left, open(second, "rb") as right:
        while True:
            chunk = left.read(_CHUNK)
            if chunk != right.read(_CHUNK):
                return False
            if not chunk:
                return True


class ProcessLock:
    """A file only one running UniFile can hold. The system frees it if the program dies."""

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

    def release(self, *, remove: bool = False) -> None:
        if self._handle is None:
            return
        self._handle.close()  # closing the file gives the lock back
        self._handle = None
        if remove:
            _discard(self._path)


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


def _bin_record(path: str) -> tuple[str, int, int]:
    """Read one of the Recycle Bin's index files: the old path, the size and when it was deleted."""
    with open(path, "rb") as file:
        data = file.read()
    version, size, deleted = struct.unpack_from("<qqq", data)
    if version == 1:  # before Windows 10 the path had a fixed length
        name = data[24:24 + 520]
    else:
        name = data[28:28 + 2 * struct.unpack_from("<i", data, 24)[0]]
    return name.decode("utf-16-le", "replace").split("\0")[0], size, deleted


def restore_recycled(path: str, size: int | None = None) -> None:
    """Put the file that was last recycled from *path* back there. *size* rules out other ones."""
    if not _WINDOWS:
        raise StepError("it's in the trash. Restore it from there.")
    found = []
    bin_folder = os.path.join(os.path.splitdrive(os.path.abspath(path))[0] + os.sep, "$Recycle.Bin")
    for owner in _names(bin_folder):  # other people's folders can't be read, so only one has anything
        folder = os.path.join(bin_folder, owner)
        for name in _names(folder):
            if not name.upper().startswith("$I"):
                continue
            index, content = os.path.join(folder, name), os.path.join(folder, "$R" + name[2:])
            try:
                old_path, old_size, deleted = _bin_record(index)
            except (OSError, struct.error):
                continue
            if path_key(old_path) == path_key(path) and size in (None, old_size) and os.path.isfile(content):
                found.append((deleted, index, content))
    if not found:
        raise StepError("it isn't in the Recycle Bin any more.")
    _deleted, index, content = max(found)
    make_folders(os.path.dirname(path))
    move_file(content, path)
    _discard(index)


def _names(folder: str) -> list[str]:
    try:
        return os.listdir(folder)
    except OSError:
        return []
