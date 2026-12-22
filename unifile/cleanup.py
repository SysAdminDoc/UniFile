"""UniFile — Cleanup Tools: scanners for empty folders, empty files,
temp files, broken/corrupt files, and big file finder.

Inspired by Czkawka, DropIt, File Juggler, and Duplicate Cleaner Pro."""

import ctypes
import os
import re
import stat
import sys
import tarfile
import time
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from uuid import uuid4

from unifile.config import _APP_DATA_DIR, is_protected, is_protected_itself
from unifile.fileops import StepError, is_gone, leads_elsewhere
from unifile.journal import Journal
from unifile.walker import Skipped, Walk

_SWEEP_SYSTEM_DIRS = frozenset({
    ".git", ".svn", ".hg", "__pycache__", "node_modules",
    ".Spotlight-V100", ".Trashes", ".fseventsd", "System Volume Information",
    "$RECYCLE.BIN", "Recovery",
})

# ── Data classes for scan results ────────────────────────────────────────────

@dataclass
class CleanupItem:
    """Universal result item from any cleanup scanner."""
    path: str
    size: int = 0
    reason: str = ""          # human-readable explanation
    category: str = ""        # scanner category (empty_folder, temp_file, etc.)
    modified: float = 0.0     # mtime
    selected: bool = True     # pre-selected for action


def _walk(root: str, *, depth: int | None = None, hidden: bool = True, clutter: bool = False,
          ignore_system: bool = True, skipped: Skipped | None = None) -> Walk:
    """List what a cleanup may look at. Hidden files are part of the job here."""
    def protected(path: str) -> bool:
        if os.path.basename(path) in _SWEEP_SYSTEM_DIRS:
            return ignore_system
        return is_protected(path) if ignore_system else is_protected_itself(path)

    return Walk(root, depth=depth, hidden=hidden, clutter=clutter, protected=protected, skipped=skipped)


# ── Empty Folder Scanner ─────────────────────────────────────────────────────

def scan_empty_folders(root: str, *, ignore_hidden: bool = True,
                       ignore_system: bool = True,
                       progress_cb: Callable = None,
                       item_cb: Callable = None, skipped: Skipped | None = None) -> list[CleanupItem]:
    """Find all empty directories (recursively) under root.
    A folder is 'empty' if it contains no files — only other empty folders.
    Returns deepest-first order so deletion is safe top-down."""

    results = []
    empty = set()
    walk = _walk(root, hidden=not ignore_hidden, ignore_system=ignore_system, skipped=skipped)
    # Each folder comes before the ones inside it, so going backwards settles those first.
    for folder in reversed(list(walk.folders())):
        if not folder.depth or folder.files or folder.left or not empty.issuperset(folder.folders):
            continue
        empty.add(folder.path)
        try:
            modified = os.stat(folder.path).st_mtime
        except OSError:
            modified = 0
        item = CleanupItem(path=folder.path, size=0, reason="Empty directory",
                           category="empty_folder", modified=modified)
        results.append(item)
        if progress_cb:
            progress_cb(f"Empty: {folder.path}")
        if item_cb:
            item_cb(item)

    return results


# ── Empty / Zero-Byte File Scanner ───────────────────────────────────────────

def scan_empty_files(root: str, *, depth: int = 99, ignore_system: bool = True,
                     progress_cb: Callable = None,
                     item_cb: Callable = None, skipped: Skipped | None = None) -> list[CleanupItem]:
    """Find all zero-byte files under root."""
    results = []
    for found in _walk(root, depth=depth, ignore_system=ignore_system, skipped=skipped):
        if found.info.st_size:
            continue
        item = CleanupItem(path=found.path, size=0, reason="Zero-byte file",
                           category="empty_file", modified=found.info.st_mtime)
        results.append(item)
        if progress_cb:
            progress_cb(f"Empty file: {found.path}")
        if item_cb:
            item_cb(item)

    return results


# ── Temporary File Scanner ───────────────────────────────────────────────────

# Patterns that identify temporary/junk files
_TEMP_PATTERNS = [
    # Editor swap/backup files
    (re.compile(r'^~\$'), "Office lock file"),
    (re.compile(r'^~lock\.'), "LibreOffice lock file"),
    (re.compile(r'^\.~lock\.'), "LibreOffice lock file"),
    (re.compile(r'\.swp$', re.I), "Vim swap file"),
    (re.compile(r'\.swo$', re.I), "Vim swap file"),
    (re.compile(r'\.swn$', re.I), "Vim swap file"),
    # Temp/backup extensions
    (re.compile(r'\.tmp$', re.I), "Temporary file"),
    (re.compile(r'\.temp$', re.I), "Temporary file"),
    (re.compile(r'\.bak$', re.I), "Backup file"),
    (re.compile(r'\.old$', re.I), "Old backup file"),
    (re.compile(r'\.orig$', re.I), "Original backup file"),
    (re.compile(r'\.cache$', re.I), "Cache file"),
    # Download fragments
    (re.compile(r'\.crdownload$', re.I), "Chrome incomplete download"),
    (re.compile(r'\.part$', re.I), "Partial download"),
    (re.compile(r'\.partial$', re.I), "Partial download"),
    (re.compile(r'\.download$', re.I), "Incomplete download"),
    (re.compile(r'\.opdownload$', re.I), "Opera incomplete download"),
    # OS junk
    (re.compile(r'^Thumbs\.db$', re.I), "Windows thumbnail cache"),
    (re.compile(r'^desktop\.ini$', re.I), "Windows folder config"),
    (re.compile(r'^\.DS_Store$'), "macOS folder metadata"),
    (re.compile(r'^\.localized$'), "macOS localization file"),
    (re.compile(r'^\._'), "macOS resource fork"),
    (re.compile(r'^__MACOSX$'), "macOS archive artifact"),
    # Log/dump files
    (re.compile(r'\.log$', re.I), "Log file"),
    (re.compile(r'\.dmp$', re.I), "Crash dump file"),
    (re.compile(r'^hs_err_pid\d+\.log$'), "Java crash log"),
    # Thumbnail databases
    (re.compile(r'^\.thumbnails$'), "Thumbnail cache directory"),
    (re.compile(r'^ehthumbs\.db$', re.I), "Windows thumbnail cache"),
    (re.compile(r'^ehthumbs_vista\.db$', re.I), "Windows thumbnail cache"),
    # Zone identifiers
    (re.compile(r':Zone\.Identifier$'), "Windows zone identifier"),
    (re.compile(r'\.Zone\.Identifier$'), "Windows zone identifier"),
]


def scan_temp_files(root: str, *, depth: int = 99, include_logs: bool = False,
                    min_age_days: int = 0,
                    progress_cb: Callable = None,
                    item_cb: Callable = None, skipped: Skipped | None = None) -> list[CleanupItem]:
    """Find temporary, junk, and abandoned download files under root."""
    results = []
    now = time.time()
    min_age_secs = min_age_days * 86400

    # Build active pattern list
    patterns = [(p, reason) for p, reason in _TEMP_PATTERNS
                if include_logs or "Log file" not in reason]

    for found in _walk(root, depth=depth, clutter=True, skipped=skipped):
        reason = next((reason for pattern, reason in patterns if pattern.search(found.name)), None)
        if reason is None or min_age_secs and now - found.info.st_mtime < min_age_secs:
            continue
        item = CleanupItem(path=found.path, size=found.info.st_size, reason=reason,
                           category="temp_file", modified=found.info.st_mtime)
        results.append(item)
        if progress_cb:
            progress_cb(f"Temp: {found.path}")
        if item_cb:
            item_cb(item)

    return results


# ── Broken / Corrupt File Scanner ────────────────────────────────────────────

# Magic bytes for common file formats (first N bytes → expected format)
_MAGIC_HEADERS = {
    # Images
    '.jpg':  [b'\xff\xd8\xff'],
    '.jpeg': [b'\xff\xd8\xff'],
    '.png':  [b'\x89PNG\r\n\x1a\n'],
    '.gif':  [b'GIF87a', b'GIF89a'],
    '.bmp':  [b'BM'],
    '.webp': [b'RIFF'],  # RIFF....WEBP
    '.tiff': [b'II\x2a\x00', b'MM\x00\x2a'],
    '.tif':  [b'II\x2a\x00', b'MM\x00\x2a'],
    '.ico':  [b'\x00\x00\x01\x00'],
    '.svg':  [b'<?xml', b'<svg'],
    # Audio
    '.mp3':  [b'ID3', b'\xff\xfb', b'\xff\xf3', b'\xff\xf2'],
    '.wav':  [b'RIFF'],
    '.flac': [b'fLaC'],
    '.ogg':  [b'OggS'],
    '.m4a':  [b'\x00\x00\x00'],  # ftyp box (variable offset)
    # Video
    '.mp4':  [b'\x00\x00\x00'],  # ftyp box
    '.avi':  [b'RIFF'],
    '.mkv':  [b'\x1a\x45\xdf\xa3'],
    '.webm': [b'\x1a\x45\xdf\xa3'],
    '.mov':  [b'\x00\x00\x00'],  # ftyp/moov
    '.flv':  [b'FLV'],
    '.wmv':  [b'\x30\x26\xb2\x75'],
    # Documents
    '.pdf':  [b'%PDF'],
    '.docx': [b'PK\x03\x04'],  # ZIP-based
    '.xlsx': [b'PK\x03\x04'],
    '.pptx': [b'PK\x03\x04'],
    '.odt':  [b'PK\x03\x04'],
    '.ods':  [b'PK\x03\x04'],
    '.doc':  [b'\xd0\xcf\x11\xe0'],  # OLE2
    '.xls':  [b'\xd0\xcf\x11\xe0'],
    '.ppt':  [b'\xd0\xcf\x11\xe0'],
    # Archives
    '.zip':  [b'PK\x03\x04', b'PK\x05\x06'],
    '.rar':  [b'Rar!\x1a\x07'],
    '.7z':   [b'7z\xbc\xaf\x27\x1c'],
    '.gz':   [b'\x1f\x8b'],
    '.bz2':  [b'BZh'],
    '.xz':   [b'\xfd7zXZ\x00'],
    '.tar':  [b'ustar'],  # at offset 257
    # Executables
    '.exe':  [b'MZ'],
    '.dll':  [b'MZ'],
    # Fonts
    '.ttf':  [b'\x00\x01\x00\x00'],
    '.otf':  [b'OTTO'],
    '.woff': [b'wOFF'],
    '.woff2':[b'wOF2'],
}

# Archives we can validate more deeply
_ARCHIVE_EXTS = frozenset({'.zip', '.tar', '.tar.gz', '.tgz', '.tar.bz2', '.tar.xz'})


def _check_magic(fpath: str, ext: str) -> str | None:
    """Check if file magic bytes match expected format. Returns error string or None."""
    headers = _MAGIC_HEADERS.get(ext.lower())
    if not headers:
        return None

    try:
        with open(fpath, 'rb') as f:
            # Read enough bytes for the longest header
            max_len = max(len(h) for h in headers)
            data = f.read(max(max_len, 16))

        if not data:
            return "File is empty"

        # Special case: .tar files have magic at offset 257
        if ext.lower() in ('.tar',):
            try:
                with open(fpath, 'rb') as f:
                    f.seek(257)
                    tar_magic = f.read(5)
                if tar_magic == b'ustar':
                    return None
            except OSError:
                pass
            return "Invalid tar header (expected 'ustar' at offset 257)"

        # Check if any expected header matches
        for header in headers:
            if data[:len(header)] == header:
                return None

        return f"Invalid header: expected {headers[0][:8]!r}, got {data[:8]!r}"

    except (OSError, PermissionError) as e:
        return f"Cannot read: {e}"


def _check_archive_integrity(fpath: str, ext: str) -> str | None:
    """Validate archive integrity. Returns error string or None."""
    ext_lower = ext.lower()
    try:
        if ext_lower == '.zip':
            with zipfile.ZipFile(fpath, 'r') as zf:
                bad = zf.testzip()
                if bad:
                    return f"Corrupt entry in ZIP: {bad}"
        elif ext_lower in ('.tar', '.tar.gz', '.tgz', '.tar.bz2', '.tar.xz'):
            mode = 'r'
            if ext_lower in ('.tar.gz', '.tgz'):
                mode = 'r:gz'
            elif ext_lower == '.tar.bz2':
                mode = 'r:bz2'
            elif ext_lower == '.tar.xz':
                mode = 'r:xz'
            with tarfile.open(fpath, mode) as tf:
                tf.getmembers()  # will raise on corrupt
    except (zipfile.BadZipFile, tarfile.TarError, OSError, EOFError) as e:
        return f"Corrupt archive: {e}"
    return None


def scan_broken_files(root: str, *, depth: int = 99,
                      check_archives: bool = True,
                      progress_cb: Callable = None,
                      item_cb: Callable = None, skipped: Skipped | None = None) -> list[CleanupItem]:
    """Find files with invalid headers (wrong magic bytes) or corrupt archives."""
    results = []
    for found in _walk(root, depth=depth, skipped=skipped):
        ext = os.path.splitext(found.name)[1]
        # Very small files are likely placeholders
        if not ext or found.info.st_size < 8:
            continue
        error = _check_magic(found.path, ext)
        if error:
            error, label = f"Invalid file format: {error}", "Broken"
        elif check_archives and ext.lower() in _ARCHIVE_EXTS:
            error, label = _check_archive_integrity(found.path, ext), "Corrupt archive"
        if not error:
            continue
        item = CleanupItem(path=found.path, size=found.info.st_size, reason=error,
                           category="broken_file", modified=found.info.st_mtime)
        results.append(item)
        if progress_cb:
            progress_cb(f"{label}: {found.path}")
        if item_cb:
            item_cb(item)

    return results


# ── Extension Mismatch Scanner ───────────────────────────────────────────────

_MAGIC_TO_EXT = {
    b'\x89PNG': '.png',
    b'\xff\xd8\xff': '.jpg',
    b'GIF87a': '.gif',
    b'GIF89a': '.gif',
    b'RIFF': '.avi/.webp/.wav',
    b'%PDF': '.pdf',
    b'PK\x03\x04': '.zip/.docx/.xlsx/.pptx/.odt/.ods/.jar/.apk/.epub/.cbz/.xpi/.nupkg',
    b'\xd0\xcf\x11\xe0': '.doc/.xls/.ppt/.msg/.msi',
    b'MZ': '.exe/.dll/.sys',
    b'\x1f\x8b': '.gz/.tgz',
    b'Rar!\x1a\x07': '.rar',
    b'7z\xbc\xaf\x27\x1c': '.7z',
    b'fLaC': '.flac',
    b'ID3': '.mp3',
    b'\xff\xfb': '.mp3',
    b'OggS': '.ogg',
    b'\x1a\x45\xdf\xa3': '.mkv/.webm',
}


def _detect_actual_type(fpath: str) -> str | None:
    """Identify a file's actual type from magic bytes. Returns extension hint or None."""
    try:
        with open(fpath, 'rb') as f:
            header = f.read(16)
    except (OSError, PermissionError):
        return None
    if not header or len(header) < 4:
        return None
    for magic, ext in _MAGIC_TO_EXT.items():
        if header[:len(magic)] == magic:
            return ext
    return None


def scan_mismatched_extensions(root: str, *, depth: int = 99,
                               progress_cb: Callable = None, item_cb: Callable = None,
                               skipped: Skipped | None = None) -> list[CleanupItem]:
    """Find files whose extension doesn't match their actual content type."""
    results = []
    for found in _walk(root, depth=depth, skipped=skipped):
        ext = os.path.splitext(found.name)[1]
        if not ext or found.info.st_size < 8:
            continue
        actual = _detect_actual_type(found.path)
        if not actual or ext.lower() in actual.split('/'):
            continue
        item = CleanupItem(path=found.path, size=found.info.st_size,
                           reason=f"Extension '{ext}' but content is {actual}",
                           category="mismatched_extension", modified=found.info.st_mtime, selected=False)
        results.append(item)
        if progress_cb:
            progress_cb(f"Mismatch: {found.path}")
        if item_cb:
            item_cb(item)

    return results


# ── Big File Finder ──────────────────────────────────────────────────────────

def scan_big_files(root: str, *, min_size_mb: float = 100.0, depth: int = 99,
                   limit: int = 500,
                   progress_cb: Callable = None,
                   item_cb: Callable = None, skipped: Skipped | None = None) -> list[CleanupItem]:
    """Find the largest files under root, above min_size_mb threshold."""
    results = []
    min_bytes = int(min_size_mb * 1024 * 1024)

    for found in _walk(root, depth=depth, skipped=skipped):
        size = found.info.st_size
        if size < min_bytes:
            continue
        item = CleanupItem(path=found.path, size=size, reason=f"Large file ({_fmt_size(size)})",
                           category="big_file", modified=found.info.st_mtime)
        results.append(item)
        if progress_cb:
            progress_cb(f"Big: {found.path}")
        if item_cb:
            item_cb(item)

    # Sort by size descending, limit results
    results.sort(key=lambda x: x.size, reverse=True)
    return results[:limit]


# ── Duplicate Folder Scanner ─────────────────────────────────────────────────

def scan_duplicate_folders(root: str, *, depth: int = 3,
                           progress_cb: Callable = None) -> list[tuple]:
    """Find folders with identical content (same files by hash).
    Returns list of (canonical_folder, [duplicate_folders]) tuples."""
    import hashlib
    from collections import defaultdict

    folder_hashes = {}  # path -> composite hash
    root_depth = root.rstrip(os.sep).count(os.sep)

    for dirpath, dirnames, filenames in os.walk(root, topdown=False):
        current_depth = dirpath.rstrip(os.sep).count(os.sep) - root_depth
        if current_depth > depth:
            continue

        if not filenames:
            continue

        # Build composite hash from sorted file names + sizes
        hasher = hashlib.sha256()
        file_entries = []
        try:
            for fname in sorted(filenames):
                fpath = os.path.join(dirpath, fname)
                try:
                    st = os.stat(fpath)
                    file_entries.append((fname, st.st_size))
                except OSError:
                    continue
        except PermissionError:
            continue

        if not file_entries:
            continue

        for fname, fsize in file_entries:
            hasher.update(f"{fname}:{fsize}".encode())

        folder_hashes[dirpath] = hasher.hexdigest()

        if progress_cb:
            progress_cb(f"Hashing: {dirpath}")

    # Group by hash
    hash_groups = defaultdict(list)
    for path, h in folder_hashes.items():
        hash_groups[h].append(path)

    # Return only groups with duplicates
    results = []
    for h, paths in hash_groups.items():
        if len(paths) > 1:
            paths.sort(key=lambda p: len(p))  # shortest path = canonical
            results.append((paths[0], paths[1:]))

    return results


# ── Orphaned Shortcut Scanner (Windows) ──────────────────────────────────────

_VARIABLE = re.compile(r"%[^%\\]+%")


def scan_orphaned_shortcuts(root: str, *, depth: int = 99,
                            progress_cb: Callable = None, item_cb: Callable = None,
                            skipped: Skipped | None = None) -> list[CleanupItem]:
    """Find .lnk shortcuts whose target is certainly gone (Windows only)."""
    results = []
    drives: dict[str, bool] = {}
    for found in _walk(root, depth=depth, skipped=skipped):
        target = _missing_target(found.path, drives) if found.name.lower().endswith('.lnk') else ""
        if not target:
            continue
        item = CleanupItem(path=found.path, size=found.info.st_size, reason=f"Target missing: {target}",
                           category="orphaned_shortcut", modified=found.info.st_mtime)
        results.append(item)
        if progress_cb:
            progress_cb(f"Orphaned: {found.path}")
        if item_cb:
            item_cb(item)

    return results


def _missing_target(shortcut: str, drives: dict[str, bool]) -> str:
    """Return what a shortcut leads to when that's certainly gone, else "".

    Nothing can be said about a file on a share that's offline or a drive that isn't plugged in.
    *drives* remembers which are there, since an offline server takes seconds to not answer.
    """
    targets = _shortcut_targets(shortcut)
    if not targets or not all(_surely_missing(target, drives) for target in targets):
        return ""
    # A double click still finds a target that was renamed, moved, or copied along with its shortcut.
    found = _shortcut_targets(shortcut, resolve=True)
    return targets[0] if found and all(_surely_missing(target, drives) for target in found) else ""


def _surely_missing(target: str, drives: dict[str, bool]) -> bool:
    # Windows cuts off targets that are too long for a shortcut, and a variable can be known to another user.
    if len(target) >= 259 or _VARIABLE.search(target):
        return False
    drive = os.path.splitdrive(target)[0] + os.sep
    if drive not in drives:
        drives[drive] = _is_fixed(drive)
    return drives[drive] and is_gone(target)


def _shortcut_targets(shortcut: str, *, resolve: bool = False) -> list[str]:
    """Where a .lnk leads, as it's written down and as Windows finds it. Empty when it isn't a file.

    With *resolve*, Windows also looks for what was renamed or moved. It never changes the shortcut.
    """
    if sys.platform != 'win32':
        return []
    try:
        import pythoncom
        from win32com.shell import shell
    except ImportError:
        return []
    pythoncom.CoInitialize()  # every thread that uses COM needs its own
    link = None
    try:
        link = pythoncom.CoCreateInstance(
            shell.CLSID_ShellLink, None, pythoncom.CLSCTX_INPROC_SERVER, shell.IID_IShellLink)
        link.QueryInterface(pythoncom.IID_IPersistFile).Load(shortcut)
        if resolve:
            no_window, no_saving, no_guessing, two_seconds = 0x1, 0x8, 0x10, 2000 << 16
            try:
                link.Resolve(0, no_window | no_saving | no_guessing | two_seconds)
            except pythoncom.com_error:
                pass  # Windows didn't find it either
        found = [os.path.expandvars(link.GetPath(how)[0]) for how in (shell.SLGP_RAWPATH, 0)]
    except pythoncom.com_error:  # not a real shortcut
        return []
    finally:
        link = None
        pythoncom.CoUninitialize()
    return [target for target in dict.fromkeys(found) if target]


def _is_fixed(drive: str) -> bool:
    """Whether a drive or share is there and always the same one, unlike a card reader's or a USB stick's."""
    if sys.platform != 'win32':
        return False
    removable, optical = 2, 5
    return ctypes.windll.kernel32.GetDriveTypeW(drive) not in (removable, optical) and os.path.exists(drive)


# ── Combined cleanup sweep ───────────────────────────────────────────────────

def scan_sweep(root: str, *, ignore_hidden: bool = True,
               ignore_system: bool = True, depth: int = 99,
               progress_cb: Callable = None,
               item_cb: Callable = None, skipped: Skipped | None = None) -> list[CleanupItem]:
    """Find empty folders, zero-byte files, and orphaned shortcuts together.

    The three scanners intentionally share the same root and return one
    reviewable result set.  A path can only appear once; an orphaned shortcut
    wins over a zero-byte classification when a malformed ``.lnk`` matches
    both checks.
    """
    scanned = []
    scanned.extend(scan_empty_folders(
        root,
        ignore_hidden=ignore_hidden,
        ignore_system=ignore_system,
        progress_cb=progress_cb,
    ))
    scanned.extend(scan_empty_files(
        root,
        depth=depth,
        ignore_system=ignore_system,
        progress_cb=progress_cb,
        skipped=skipped,  # all three go through the same folders, so one of them keeps count
    ))
    scanned.extend(scan_orphaned_shortcuts(
        root,
        depth=depth,
        progress_cb=progress_cb,
    ))

    root_norm = os.path.normcase(os.path.normpath(root))
    by_path: dict[str, CleanupItem] = {}
    for item in scanned:
        try:
            relative = os.path.relpath(item.path, root_norm)
            parts = tuple(part for part in relative.split(os.sep) if part not in ("", "."))
        except (TypeError, ValueError):
            parts = ()
        if ignore_hidden and any(part.startswith(".") for part in parts):
            continue
        if ignore_system and any(part in _SWEEP_SYSTEM_DIRS for part in parts):
            continue
        key = os.path.normcase(os.path.normpath(item.path))
        previous = by_path.get(key)
        if previous is None:
            by_path[key] = item
            continue
        if item.category == "orphaned_shortcut":
            by_path[key] = item

    results = list(by_path.values())
    if item_cb:
        for item in results:
            item_cb(item)
    return results


# ── Old Download Scanner ─────────────────────────────────────────────────────

def scan_old_downloads(root: str, *, days_old: int = 90,
                       progress_cb: Callable = None,
                       item_cb: Callable = None, skipped: Skipped | None = None) -> list[CleanupItem]:
    """Find files not accessed/modified in N days. Useful for Downloads cleanup."""
    results = []
    cutoff = time.time() - (days_old * 86400)

    for found in _walk(root, depth=0, clutter=True, skipped=skipped):
        last_access = max(found.info.st_mtime, found.info.st_atime)
        if last_access >= cutoff:
            continue
        age_days = int((time.time() - last_access) / 86400)
        item = CleanupItem(path=found.path, size=found.info.st_size,
                           reason=f"Not accessed in {age_days} days",
                           category="old_file", modified=found.info.st_mtime)
        results.append(item)
        if progress_cb:
            progress_cb(f"Old: {found.path}")
        if item_cb:
            item_cb(item)

    results.sort(key=lambda x: x.modified)
    return results


# ── Utility ──────────────────────────────────────────────────────────────────

def _fmt_size(size_bytes: int) -> str:
    """Format file size as human-readable string."""
    for unit in ('B', 'KB', 'MB', 'GB', 'TB'):
        if size_bytes < 1024:
            return f"{size_bytes:.1f} {unit}" if unit != 'B' else f"{size_bytes} B"
        size_bytes /= 1024
    return f"{size_bytes:.1f} PB"


def _still_empty(folder: str) -> bool:
    """Whether there's really no file anywhere in *folder*, by the plain list of names in it."""
    pending = [folder]
    while pending:
        with os.scandir(pending.pop()) as listing:
            for entry in listing:
                info = entry.stat(follow_symlinks=False)
                # Windows would look into "foo" when asked for "foo.", so that one can't be checked.
                if not stat.S_ISDIR(info.st_mode) or leads_elsewhere(info) or entry.name.endswith((".", " ")):
                    return False
                pending.append(entry.path)
    return True


def _check_again(item: CleanupItem) -> None:
    """Raise StepError when what the scan said about *item* isn't so any more."""
    try:
        info = os.lstat(item.path)
        if item.category == "empty_folder" and not _still_empty(item.path):
            raise StepError("There's something in it now.")
        if item.category == "empty_file" and info.st_size:
            raise StepError("There's something in it now.")
        if item.category != "empty_folder" and item.modified and (info.st_size, info.st_mtime) != (
                item.size, item.modified):
            raise StepError("It changed since the scan.")
        if item.category == "orphaned_shortcut" and not _missing_target(item.path, {}):
            raise StepError("It may work again.")
    except OSError as exc:
        raise StepError(f"It can't be checked right now: {exc.strerror or exc}") from exc


def delete_items(items: list[CleanupItem], *, use_trash: bool = True,
                 progress_cb: Callable = None) -> tuple:
    """Delete selected cleanup items.

    Safe deletion is fail-closed: when ``use_trash`` is true, an unavailable
    ``send2trash`` dependency must never turn a recoverable cleanup into a
    permanent delete.  Callers that explicitly choose ``use_trash=False``
    retain the existing irreversible behavior.

    Returns ``(success_count, fail_count, freed_bytes)``.
    """
    success = 0
    failed = 0
    freed = 0

    # Try to use send2trash for safe deletion
    _send2trash = None
    if use_trash:
        try:
            from send2trash import send2trash as _send2trash
        except ImportError:
            _send2trash = None

    selected_items = [
        item for item in items
        if item.selected and not is_protected(item.path)
    ]
    if use_trash and _send2trash is None:
        message = (
            "Skipped: send2trash is not installed; no files were deleted. "
            "Install it with: pip install send2trash."
        )
        for item in selected_items:
            failed += 1
            if progress_cb:
                progress_cb(f"{message} ({item.path})")
        return success, failed, freed

    for item in items:
        if not item.selected:
            continue
        if is_protected(item.path):
            if progress_cb:
                progress_cb(f"Skipped (protected): {item.path}")
            continue
        try:
            _check_again(item)
            if item.category == "empty_folder":
                if _send2trash:
                    _send2trash(item.path)
                else:
                    os.rmdir(item.path)
            else:
                if _send2trash:
                    _send2trash(item.path)
                else:
                    os.remove(item.path)
            freed += item.size
            success += 1
            if progress_cb:
                progress_cb(f"Deleted: {item.path}")
        except Exception as e:
            failed += 1
            if progress_cb:
                progress_cb(f"Failed: {item.path} ({e})")

    return success, failed, freed


def quarantine_items(items: list[CleanupItem], *, recovery_dir: str = None,
                     progress_cb: Callable = None, source_dir: str = "") -> tuple:
    """Move selected Sweep candidates into a private, undoable quarantine.

    Sweep candidates are deliberately moved instead of permanently deleted or
    sent to the OS recycle bin.  The moves are recorded as one run, so the
    Undo Timeline can restore a complete sweep, including nested empty folders.

    Returns ``(success_count, fail_count, freed_bytes, undo_operations)``.
    """
    selected = [
        item for item in items
        if item.selected and not is_protected(item.path)
    ]
    if not selected:
        return 0, 0, 0, []

    selected.sort(
        key=lambda item: (
            0 if item.category == "empty_folder" else 1,
            -os.path.normpath(item.path).count(os.sep),
        )
    )
    recovery_root = recovery_dir or os.path.join(_APP_DATA_DIR, "cleanup-recovery")
    batch_id = f"sweep-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{uuid4().hex[:10]}"
    batch_dir = os.path.join(recovery_root, batch_id)

    success = 0
    failed = 0
    freed = 0

    with Journal("cleanup-sweep", source_dir) as journal:
        for index, item in enumerate(selected, start=1):
            source = os.path.abspath(item.path)
            destination = os.path.join(
                batch_dir,
                f"{index:04d}_{os.path.basename(os.path.normpath(source))}",
            )
            mark = journal.mark()
            try:
                if not os.path.lexists(source):
                    raise StepError("It isn't there any more.")
                _check_again(item)
                journal.move(source, destination, category=item.category,
                             cleanup_recovery=True, reason=item.reason)
            except StepError as exc:
                failed += 1
                problems = journal.roll_back(mark)
                if progress_cb:
                    progress_cb(f"Failed: {source} ({' '.join([str(exc), *problems])})")
                continue
            success += 1
            freed += item.size
            if progress_cb:
                progress_cb(f"Moved to Recovery: {source}")
    return success, failed, freed, journal.ops
