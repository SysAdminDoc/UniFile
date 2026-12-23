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
from collections.abc import Callable, Container, Iterator
from contextlib import contextmanager
from functools import lru_cache
from itertools import count
from typing import Any

from unifile.cloud_storage import is_cloud_only, sync_root

TEMP_SUFFIX = ".unifile-part"
DATE_SLACK_NS = 2_000_000_000  # FAT drives round dates to two seconds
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
        return leads_elsewhere(os.lstat(path))
    except OSError:
        return False


def leads_elsewhere(info: os.stat_result) -> bool:
    """Like :func:`is_link`, for something already looked at."""
    # Cloud placeholders are reparse points too, but only links and mount points lead somewhere else.
    return (stat.S_ISLNK(info.st_mode)
            or getattr(info, "st_reparse_tag", 0) == getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", -1))


def is_gone(path: str) -> bool:
    """Return whether there's certainly nothing at *path*. A place that can't be read doesn't count."""
    try:
        os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return True
    except OSError:
        pass
    return False


def is_folder(path: str) -> bool:
    return os.path.isdir(path) and not is_link(path)


def identity(path: str) -> str:
    """Return what a folder keeps when it's renamed, to tell it from a newer one with the same name."""
    info = os.lstat(path)
    if not _WINDOWS or _numbers_files(path):
        return str(info.st_ino)
    return f"made {getattr(info, 'st_birthtime_ns', info.st_ctime_ns)}"


def _numbers_files(path: str) -> bool:
    """Return whether the drive gives a file one number for life. On FAT a rename changes it."""
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32")
    root = ctypes.create_unicode_buffer(32768)
    flags = wintypes.DWORD()
    return bool(kernel.GetVolumePathNameW(ctypes.c_wchar_p(path), root, len(root))
                and kernel.GetVolumeInformationW(root, None, 0, None, None, ctypes.byref(flags), None, 0)
                and flags.value & 0x01000000)  # FILE_SUPPORTS_OPEN_BY_FILE_ID


def full_name(path: str) -> str:
    """Write out short names such as PHOTOS~1, which is how the Recycle Bin remembers a file."""
    if not _WINDOWS or "~" not in path:
        return path
    import ctypes
    buffer = ctypes.create_unicode_buffer(32768)
    size = ctypes.WinDLL("kernel32").GetLongPathNameW(ctypes.c_wchar_p(path), buffer, len(buffer))
    return buffer.value if size else path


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


def copy_creation_date(src: str, dst: str) -> None:
    if not _WINDOWS:
        return
    import ctypes
    import msvcrt
    info = os.stat(src)
    made = ctypes.c_ulonglong(getattr(info, "st_birthtime_ns", info.st_ctime_ns) // 100 + 116_444_736_000_000_000)
    handle = _open_shared(dst, 0x100)  # FILE_WRITE_ATTRIBUTES
    try:
        ctypes.WinDLL("kernel32").SetFileTime(ctypes.c_void_p(msvcrt.get_osfhandle(handle)), ctypes.byref(made),
                                              None, None)
    finally:
        os.close(handle)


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


def _open_shared(path: str, access: int, share: int = 7) -> int:
    """Open a file on Windows with exactly this access, and say what others may do with it meanwhile."""
    import ctypes
    import msvcrt
    from ctypes import wintypes
    create = ctypes.WinDLL("kernel32", use_last_error=True).CreateFileW
    create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                       wintypes.DWORD, wintypes.HANDLE]
    create.restype = wintypes.HANDLE
    handle = create(path, access, share, None, 3, 0, None)  # OPEN_EXISTING
    if handle == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    return msvcrt.open_osfhandle(handle, os.O_RDONLY)


class _Leaving:
    """A file on its way to another drive. While it's open here, Windows lets nobody else write to it."""

    def __init__(self, path: str):
        self._path = path
        self._handle = (_open_shared(path, 0x80000000, 1 | 4) if _WINDOWS  # read; others may read and delete
                        else os.open(path, os.O_RDONLY))
        self._before = os.fstat(self._handle)

    def __enter__(self) -> _Leaving:
        return self

    def __exit__(self, *_exc: object) -> None:
        os.close(self._handle)

    def _check(self, now: os.stat_result) -> None:
        before = self._before
        if not os.path.samestat(now, before) or (now.st_size, now.st_mtime_ns) != (before.st_size, before.st_mtime_ns):
            raise StepError("The file changed while it was being moved, so it was left alone.")

    def remove(self) -> None:
        """Remove the file, unless it was changed or another one has its name by now."""
        if not _WINDOWS:
            self._check(os.stat(self._path))
            os.remove(self._path)
            return
        import ctypes
        import msvcrt
        from ctypes import wintypes
        set_information = ctypes.WinDLL("kernel32", use_last_error=True).SetFileInformationByHandle
        set_information.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
        handle = _open_shared(self._path, 0x00010000 | 0x80)  # DELETE and FILE_READ_ATTRIBUTES
        try:
            self._check(os.fstat(handle))
            flags = wintypes.DWORD(0x1 | 0x2 | 0x10)  # delete, free the name at once, even when it's read-only
            if set_information(msvcrt.get_osfhandle(handle), 21, ctypes.byref(flags), 4):
                return
            with unlocked(self._path):  # FAT and network drives only know the older way
                if not set_information(msvcrt.get_osfhandle(handle), 4, ctypes.byref(ctypes.c_byte(1)), 1):
                    raise ctypes.WinError(ctypes.get_last_error())
        finally:
            os.close(handle)


def _flush(path: str) -> None:
    """Wait until a copy is on its drive and not just in memory, because the original goes away next."""
    if not _WINDOWS:
        handle = os.open(path, os.O_RDONLY)
        try:
            os.fsync(handle)
        except OSError as exc:
            if exc.errno not in (errno.EINVAL, errno.ENOTSUP):
                raise
        finally:
            os.close(handle)
        return
    import ctypes
    import msvcrt
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    with unlocked(path):
        handle = _open_shared(path, 0x40000000)  # GENERIC_WRITE
        try:
            if not kernel.FlushFileBuffers(ctypes.c_void_p(msvcrt.get_osfhandle(handle))):
                error = ctypes.get_last_error()
                if error not in (1, 50):  # some network drives have no such thing
                    raise ctypes.WinError(error)
        finally:
            os.close(handle)


def _crosses_drives(exc: OSError) -> bool:
    return exc.errno == errno.EXDEV or getattr(exc, "winerror", None) == 17


def _in_cloud(info: os.stat_result) -> bool:
    return is_cloud_only("", getattr(info, "st_file_attributes", 0), stat.S_ISDIR(info.st_mode))


def _holds_cloud_only(folder: str) -> bool:
    pending = [folder]
    while pending:
        for entry in _entries(pending.pop()):
            info = entry.stat(follow_symlinks=False)
            if leads_elsewhere(info):
                continue
            if _in_cloud(info):
                return True
            if stat.S_ISDIR(info.st_mode):
                pending.append(entry.path)
    return False


def _keep_in_cloud_folder(src: str, dst: str) -> None:
    """Refuse to take files that are only in the cloud out of the folder their sync app looks after.

    Windows would download a single file for that. In a folder it moves the empty stand-ins without a
    word, and nothing can fill them any more.
    """
    info = os.lstat(src)
    folder = stat.S_ISDIR(info.st_mode)
    if leads_elsewhere(info) or not folder and not _in_cloud(info):
        return
    home, parent = sync_root(src), os.path.dirname(dst)
    if home == sync_root(parent) if home is not None else info.st_dev == os.stat(parent).st_dev:
        return
    if not folder:
        raise StepError("It's only in the cloud, and moving it out of its sync folder would download it. "
                        "Make it available offline first.")
    if _in_cloud(info) or _holds_cloud_only(src):
        raise StepError("It holds files that are only in the cloud, and they'd be lost outside their sync "
                        "folder. Make them available offline first.")


def move_file(src: str, dst: str) -> None:
    """Move a file to *dst*, which must be free and in a folder that exists."""
    try:
        _keep_in_cloud_folder(src, dst)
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
    try:
        with _Leaving(src) as original:
            copy_file(src, dst)
            try:
                _flush(dst)
                original.remove()
            except (OSError, StepError):
                _discard(dst)  # the original is still in place, so take the fresh copy away again
                raise
    except OSError as exc:
        _raise_readable(exc, src)


def rename_folder(src: str, dst: str) -> None:
    """Move a folder, or a link of any kind, in one step on the drive it's already on."""
    try:
        _keep_in_cloud_folder(src, dst)
        _rename_new(src, dst)
    except OSError as exc:
        if _crosses_drives(exc):
            raise OtherDrive("The folder is going to another drive.") from exc
        if isinstance(exc, PermissionError) and getattr(exc, "winerror", None) == 5 and is_folder(src):
            raise FileBusy(f"Something in {os.path.basename(src)} is open in another program, "
                           "or Windows denied access to it.") from exc
        _raise_readable(exc, src)


def move_folder(src: str, dst: str) -> None:
    """Move a folder, also to another drive. If a file in it can't go, all of them stay."""
    try:
        rename_folder(src, dst)
        return
    except OtherDrive:
        if is_link(src) or any(is_link(os.path.join(folder, name))
                               for folder, folders, files in os.walk(src) for name in folders + files):
            raise StepError("A link can't be moved to another drive.") from None
    moved: list[tuple[str, str]] = []
    try:
        for folder, _folders, files in os.walk(src):
            target = os.path.normpath(os.path.join(dst, os.path.relpath(folder, src)))
            make_folders(target)
            for name in files:
                move_file(os.path.join(folder, name), os.path.join(target, name))
                moved.append((os.path.join(target, name), os.path.join(folder, name)))
    except StepError:
        for now, before in reversed(moved):
            move_file(now, before)
        _remove_empty_tree(dst)
        raise
    _remove_empty_tree(src)


def _remove_empty_tree(root: str) -> None:
    for folder, _folders, _files in os.walk(root, topdown=False):
        try:
            os.rmdir(folder)
        except OSError:
            pass  # something is still in there


def delete_file(path: str) -> None:
    """Remove a file for good. There is no way back from this one."""
    try:
        os.remove(path)
    except OSError as exc:
        _raise_readable(exc, path)


def same_content(first: str, second: str, keep_going: Callable[[], None] = lambda: None) -> bool:
    """Compare two files byte by byte, reading both now. *keep_going* may raise to end it."""
    if os.path.getsize(first) != os.path.getsize(second):
        return False
    with open(first, "rb") as left, open(second, "rb") as right:
        while True:
            keep_going()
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


@lru_cache(maxsize=65536)
def _bin_record(path: str, _written: int) -> tuple[str, int, int]:
    """Read one of the Recycle Bin's index files: the old path, the size and when it was deleted."""
    with open(path, "rb") as file:
        data = file.read()
    version, size, deleted = struct.unpack_from("<qqq", data)
    if version == 1:  # before Windows 10 the path had a fixed length
        name = data[24:24 + 520]
    else:
        name = data[28:28 + 2 * struct.unpack_from("<i", data, 24)[0]]
    return name.decode("utf-16-le", "replace").split("\0")[0], size, deleted


def find_recycled(path: str, size: int | None = None, mtime_ns: int | None = None) -> tuple[str, str]:
    """Find what was recycled from *path* and return the bin's index file and the file itself.

    The size and date pick the right one when several files had that path. Without them it's the last one.
    """
    if not _WINDOWS:
        raise StepError("it's in the trash. Restore it from there.")
    path = os.path.abspath(path)
    wanted = path_key(os.path.join(full_name(os.path.dirname(path)), os.path.basename(path)))
    found = []
    bin_folder = os.path.join(os.path.splitdrive(path)[0] + os.sep, "$Recycle.Bin")
    for owner in _entries(bin_folder):  # other people's folders can't be read, so only one has anything
        for entry in _entries(owner.path):
            if not entry.name.upper().startswith("$I"):
                continue
            content = os.path.join(owner.path, "$R" + entry.name[2:])
            try:
                old_path, old_size, deleted = _bin_record(entry.path, entry.stat().st_mtime_ns)
                if size not in (None, old_size) or path_key(old_path) != wanted:
                    continue
                info = os.stat(content)
            except (OSError, struct.error):
                continue
            off = 0 if mtime_ns is None else abs(info.st_mtime_ns - mtime_ns)
            if stat.S_ISREG(info.st_mode) and off <= DATE_SLACK_NS:
                found.append((-off, deleted, entry.path, content))
    if not found:
        raise StepError("it isn't in the Recycle Bin any more.")
    return max(found)[2:]


def restore_recycled(path: str, size: int | None = None, mtime_ns: int | None = None) -> None:
    """Put a recycled file back at *path*. See :func:`find_recycled` for how it's picked."""
    index, content = find_recycled(path, size, mtime_ns)
    make_folders(os.path.dirname(path))
    move_file(content, path)
    _discard(index)


def _entries(folder: str) -> list[os.DirEntry[str]]:
    try:
        with os.scandir(folder) as found:
            return list(found)
    except OSError:
        return []
