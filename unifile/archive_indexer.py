"""UniFile — Archive Content Indexer.

Indexes the *contents* of archive files (.zip, .7z, .rar, .tar.*) so that
files-inside-archives appear in search results and classification.

Key features:
  - Reads archive file listings without extracting to disk
  - Caches results in a local SQLite database keyed by (path, mtime, size)
  - Exposes a simple `scan_file`, `scan_directory`, and `search` API
  - Background `QThread` worker for GUI use

Dependencies (all optional — falls back gracefully if absent):
  - py7zr  (7z archives)
  - rarfile  (RAR archives)
  - stdlib zipfile, tarfile  (always available)

The index database lives at:
  %APPDATA%\\UniFile\\archive_index.sqlite
"""
from __future__ import annotations

import contextlib
import errno
import json
import lzma
import os
import re
import shutil
import sqlite3
import stat
import tarfile
import tempfile
import threading
import time
import zlib
from dataclasses import dataclass, field
from pathlib import Path

from unifile.cloud_storage import is_placeholder_file
from unifile.config import _APP_DATA_DIR
from unifile.fileops import unlocked
from unifile.sqlite_policy import connect_sqlite

_DB_PATH = os.path.join(_APP_DATA_DIR, "archive_index.sqlite")
_SUPPORTED_EXTENSIONS = {".zip", ".7z", ".rar", ".tar",
                          ".tar.gz", ".tgz", ".tar.bz2", ".tbz2",
                          ".tar.xz", ".txz"}
_DEFAULT_MAX_FILES = 10_000
_MAX_DEPTH = 64
_DEFAULT_MAX_TOTAL_SIZE = 2 * 1024 * 1024 * 1024
_WINDOWS = os.name == "nt"
# Windows drops a dot or a space at the end of a name, keeps some names for devices, and takes
# "a.txt:b" for a hidden part of a.txt.
_NOT_ON_WINDOWS = re.compile(
    r'[<>:"|?*\x00-\x1f]|[. ]$|^(?:con|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³])(?:\.|$)', re.IGNORECASE)


_TAR_NOTES = (tarfile.XHDTYPE, tarfile.XGLTYPE, tarfile.SOLARIS_XHDTYPE, tarfile.GNUTYPE_LONGNAME,
              tarfile.GNUTYPE_LONGLINK)
_TAR_NOTE_LIMIT = 1024 * 1024


_NOT_WHOLE = "The archive is damaged or part of it is missing"


class ArchiveExtractionError(RuntimeError):
    """Raised when an archive cannot be extracted safely."""


class _TarInfo(tarfile.TarInfo):
    """Refuses a long name or note of many megabytes, because tarfile reads each one into memory whole.

    A damaged header is refused as well. To tarfile it's the end of the archive.
    """

    @classmethod
    def fromtarfile(cls, archive):
        try:
            return super().fromtarfile(archive)
        except (tarfile.InvalidHeaderError, tarfile.TruncatedHeaderError) as exc:
            if archive.offset == 0:  # it isn't a tar, or it's a compressed one
                raise
            raise ArchiveExtractionError(_NOT_WHOLE) from exc

    @classmethod
    def frombuf(cls, buf, encoding, errors):
        info = super().frombuf(buf, encoding, errors)
        if info.type in _TAR_NOTES and info.size > _TAR_NOTE_LIMIT:
            raise ArchiveExtractionError("The archive has a name or a note that's far too long")
        return info


def archive_temp_root() -> str:
    """Return the private temporary root used for archive workflows.

    ``LOCALAPPDATA`` is preferred on Windows so the temporary files stay out
    of the user's library and are easy to identify and clean.  The system
    temporary directory is the portable fallback for tests and non-Windows
    environments.
    """
    base = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
    return os.path.join(base, "UniFile", "temp")


def _safe_member_name(root: str, member_name: str) -> str | None:
    """Validate an archive member and return its safe destination path."""
    name = str(member_name or "").replace("\\", "/")
    if not name or name == ".":
        return None
    if name.startswith("/") or name.startswith("\\"):
        raise ArchiveExtractionError(f"Unsafe absolute archive path: {member_name}")
    if len(name) >= 2 and name[1] == ":":
        raise ArchiveExtractionError(f"Unsafe drive-qualified archive path: {member_name}")
    parts = [part for part in name.split("/") if part not in ("", ".")]
    if any(part == ".." for part in parts):
        raise ArchiveExtractionError(f"Unsafe parent traversal in archive path: {member_name}")
    if _WINDOWS and any(map(_NOT_ON_WINDOWS.search, parts)):
        raise ArchiveExtractionError(f"Windows can't use a name from the archive: {member_name}")
    if not parts:
        return None
    if len(parts) > _MAX_DEPTH:
        raise ArchiveExtractionError(f"The archive has folders nested more than {_MAX_DEPTH} deep")
    destination_root = Path(root).resolve()
    destination = (destination_root / Path(*parts)).resolve()
    try:
        destination.relative_to(destination_root)
    except ValueError as exc:
        raise ArchiveExtractionError(
            f"Archive path escapes temporary directory: {member_name}"
        ) from exc
    return str(destination)


def _validate_limits(file_count: int, total_size: int, *, max_files: int,
                     max_total_size: int) -> None:
    if file_count > max_files:
        raise ArchiveExtractionError(
            f"Archive contains more than the {max_files:,}-file safety limit"
        )
    if total_size > max_total_size:
        raise ArchiveExtractionError(
            f"Archive expands beyond the {max_total_size:,}-byte safety limit"
        )


class _Contents:
    """Checks the members of an archive one by one, so a bad archive is refused before anything is written."""

    def __init__(self, root: str, max_files: int, max_total_size: int):
        self._root = root
        self._top = os.path.normcase(Path(root).resolve())
        self._max_files, self._max_total_size = max_files, max_total_size
        self._files: set[str] = set()
        self._folders: set[str] = {self._top}
        self._size = 0

    def add(self, name: str, size: int = 0, *, is_folder: bool = False, is_link: bool = False) -> str | None:
        """Return where a member goes, or None when it's the top folder itself."""
        if is_link:
            raise ArchiveExtractionError(f"Links and device entries are not allowed in archives: {name}")
        destination = _safe_member_name(self._root, name)
        if destination is None:
            return None
        key = os.path.normcase(destination)
        if is_folder:
            folder = key
        elif key in self._files:
            raise ArchiveExtractionError(
                f"Two files in the archive have the same name: {os.path.basename(destination)}")
        else:
            self._files.add(key)
            self._size += max(0, int(size or 0))
            folder = os.path.dirname(key)
        while folder not in self._folders:  # a folder can also be there only as part of a name
            self._folders.add(folder)
            folder = os.path.dirname(folder)
        _validate_limits(max(len(self._files), len(self._folders) - 1), self._size,
                         max_files=self._max_files, max_total_size=self._max_total_size)
        return destination


def _zip_date(info) -> float:
    try:
        return time.mktime((*info.date_time, 0, 0, -1))
    except (ValueError, OverflowError):
        return time.time()


def _write_member(source, destination: str, modified: float) -> None:
    os.makedirs(os.path.dirname(destination), exist_ok=True)
    with source, open(destination, "xb") as target:
        shutil.copyfileobj(source, target)
    with contextlib.suppress(OSError, OverflowError, ValueError):  # some archives hold impossible dates
        os.utime(destination, (modified, modified))


def _mark_path(path: str) -> str:
    """Return where Windows notes that a file was downloaded. The prefix lifts the limit on a path's length."""
    path = os.path.abspath(path)
    if not path.startswith("\\\\?\\"):
        path = "\\\\?\\UNC" + path[1:] if path.startswith("\\\\") else "\\\\?\\" + path
    return path + ":Zone.Identifier"


def _carry_mark(source: str, root: str) -> None:
    """Give every file under *root* the Mark of the Web *source* has, so Windows still warns about them."""
    if not _WINDOWS:
        return
    try:
        with open(_mark_path(source), "rb") as handle:
            mark = handle.read()
    except OSError as exc:
        if exc.errno in (errno.ENOENT, errno.EINVAL):  # it has none, or its drive can't keep one
            return
        raise

    def fail(exc: OSError) -> None:
        raise exc

    for folder, _folders, names in os.walk(root, onerror=fail):
        for name in names:
            path = os.path.join(folder, name)
            info = os.stat(path)
            with unlocked(path):
                with open(_mark_path(path), "wb") as handle:
                    handle.write(mark)
                os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))  # the mark counts as a change


def _zip_member_is_link(info) -> bool:
    mode = (getattr(info, "external_attr", 0) >> 16) & 0xFFFF
    return stat.S_ISLNK(mode)


@contextlib.contextmanager
def _open_zip(path: str):
    """Open a ZIP that's whole. In one that was cut off, zipfile can find a ZIP that was packed inside."""
    import zipfile

    with zipfile.ZipFile(path, "r") as archive, open(path, "rb") as handle:
        if handle.read(4) == b"PK\x03\x04" and all(info.header_offset for info in archive.infolist()):
            raise ArchiveExtractionError(_NOT_WHOLE)
        yield archive


def _open_tar(path: str) -> tarfile.TarFile:
    try:
        return tarfile.open(path, "r:*", tarinfo=_TarInfo)
    except tarfile.ReadError as exc:
        raise ArchiveExtractionError(_NOT_WHOLE) from exc


def _tar_members(archive: tarfile.TarFile, max_total_size: int):
    """Yield the members one by one. After the last one, a tar that's whole has nothing but zeros."""
    rest = 0
    try:
        yield from archive
        while block := archive.fileobj.read(1 << 20):
            rest += len(block)
            _validate_limits(0, rest, max_files=0, max_total_size=max_total_size)
            if block.strip(b"\0"):
                raise ArchiveExtractionError(_NOT_WHOLE)
    except (tarfile.ReadError, EOFError, OSError, lzma.LZMAError, zlib.error) as exc:
        if isinstance(exc, OSError) and exc.errno:
            raise
        raise ArchiveExtractionError(_NOT_WHOLE) from exc


@contextlib.contextmanager
def _open_rar(path: str):
    """Open a RAR that's whole. On its own, rarfile lists what comes before the damage."""
    try:
        import rarfile
    except ImportError as exc:
        raise ArchiveExtractionError("Reading RAR files needs the rarfile package") from exc
    blocks = []
    try:
        archive = rarfile.RarFile(path, "r", errors="strict", info_callback=blocks.append)
    except rarfile.BadRarFile as exc:
        raise ArchiveExtractionError(_NOT_WHOLE) from exc
    with archive:
        members = archive.infolist()
        if not members and archive.needs_password():
            raise ArchiveExtractionError("The names of its files are locked with a password")
        last = blocks[-1] if blocks else None
        # Archives from before RAR 2.9 have no end block.
        if last is None or last.type != rarfile.RAR_BLOCK_ENDARC and (
                not members or max(info.extract_version for info in members) >= 29
                or last.data_offset + last.add_size > os.path.getsize(last.volume_file)):
            raise ArchiveExtractionError(_NOT_WHOLE)
        yield archive


def _extract_zip(path: str, root: str, *, max_files: int,
                 max_total_size: int) -> None:
    with _open_zip(path) as archive:
        contents = _Contents(root, max_files, max_total_size)
        destinations = [(info, contents.add(info.filename, info.file_size, is_folder=info.is_dir(),
                                            is_link=_zip_member_is_link(info))) for info in archive.infolist()]
        for info, destination in destinations:
            if destination is None:
                continue
            if info.is_dir():
                os.makedirs(destination, exist_ok=True)
                continue
            _write_member(archive.open(info, "r"), destination, _zip_date(info))


def _extract_tar(path: str, root: str, *, max_files: int,
                 max_total_size: int) -> None:
    with _open_tar(path) as archive:
        contents = _Contents(root, max_files, max_total_size)
        # One at a time: listing them all would unpack a small archive that holds terabytes of nothing.
        destinations = [(member, contents.add(member.name, member.size, is_folder=member.isdir(),
                                              is_link=not (member.isdir() or member.isfile())))
                        for member in _tar_members(archive, max_total_size)]
        for member, destination in destinations:
            if destination is None:
                continue
            if member.isdir():
                os.makedirs(destination, exist_ok=True)
                continue
            source = archive.extractfile(member)
            if source is None:
                raise ArchiveExtractionError(f"Could not read archive member: {member.name}")
            _write_member(source, destination, member.mtime)


def _validate_optional_archive_members(path: str, root: str, *, max_files: int,
                                       max_total_size: int) -> None:
    """Validate 7z/RAR listings before delegating extraction to their reader."""
    lower = path.lower()
    contents = _Contents(root, max_files, max_total_size)
    if lower.endswith(".7z"):
        try:
            import py7zr
        except ImportError as exc:
            raise ArchiveExtractionError(
                "7z extraction requires the optional py7zr dependency"
            ) from exc
        with py7zr.SevenZipFile(path, mode="r") as archive:
            for info in archive.files:
                contents.add(info.filename, info.uncompressed, is_folder=info.is_directory,
                             is_link=info.is_symlink or info.is_junction or info.is_socket)
        return
    with _open_rar(path) as archive:
        for info in archive.infolist():
            contents.add(info.filename, info.file_size, is_folder=info.is_dir(),
                         is_link=not (info.is_dir() or info.is_file()))


def _extract_optional_archive(path: str, root: str, *, max_files: int,
                              max_total_size: int) -> None:
    lower = path.lower()
    _validate_optional_archive_members(
        path, root, max_files=max_files, max_total_size=max_total_size)
    if lower.endswith(".7z"):
        import py7zr
        with py7zr.SevenZipFile(path, mode="r") as archive:
            archive.extractall(path=root)
    else:
        import rarfile
        with rarfile.RarFile(path, "r") as archive:
            archive.extractall(path=root)


def _extract_archive_to(path: str, root: str, *, max_files: int,
                        max_total_size: int) -> None:
    lower = path.lower()
    if lower.endswith(".zip"):
        _extract_zip(path, root, max_files=max_files, max_total_size=max_total_size)
    elif lower.endswith(".rar") or lower.endswith(".7z"):
        _extract_optional_archive(
            path, root, max_files=max_files, max_total_size=max_total_size)
    elif any(lower.endswith(ext) for ext in
             (".tar", ".tgz", ".tar.gz", ".tbz2", ".tar.bz2", ".txz", ".tar.xz")):
        _extract_tar(path, root, max_files=max_files, max_total_size=max_total_size)
    else:
        raise ArchiveExtractionError(f"Unsupported archive format: {path}")


@contextlib.contextmanager
def _private_folder(temp_root: str | None):
    base = os.path.abspath(temp_root or archive_temp_root())
    os.makedirs(base, exist_ok=True)
    root = tempfile.mkdtemp(prefix="archive-", dir=base)
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


@contextlib.contextmanager
def extracted_archive(path: str, *, temp_root: str | None = None,
                      max_files: int = _DEFAULT_MAX_FILES,
                      max_total_size: int = _DEFAULT_MAX_TOTAL_SIZE):
    """Extract *path* into a private temporary directory and always clean it.

    Archive member names are validated before any bytes are written.  Symlinks,
    device entries, parent traversal, absolute paths, and oversized archives
    are rejected.  Every file gets the archive's Mark of the Web.  The yielded
    directory is removed on both success and error.
    """
    archive_path = os.path.abspath(path)
    if not os.path.isfile(archive_path):
        raise ArchiveExtractionError(f"Archive not found: {path}")
    if max_files < 1 or max_total_size < 1:
        raise ValueError("Extraction safety limits must be positive")
    with _private_folder(temp_root) as root:
        _extract_archive_to(
            archive_path, root, max_files=max_files, max_total_size=max_total_size)
        _carry_mark(archive_path, root)
        yield root


@contextlib.contextmanager
def compressed_file(path: str, *, temp_root: str | None = None,
                    max_total_size: int = _DEFAULT_MAX_TOTAL_SIZE):
    """Put one file into a ZIP in a private temporary directory and always clean it.

    The limits are the ones for extracting, so what goes in can come out again.
    Yields the path of the ZIP, which has the file's Mark of the Web.
    """
    import zipfile

    name = os.path.basename(path)
    with _private_folder(temp_root) as root:
        _validate_limits(1, os.path.getsize(path), max_files=1, max_total_size=max_total_size)
        _safe_member_name(root, name)
        target = os.path.join(root, "new.zip")
        with zipfile.ZipFile(target, "x", zipfile.ZIP_DEFLATED, strict_timestamps=False) as archive:
            archive.write(path, name)
        _carry_mark(path, root)
        yield target


def classify_extracted_archive(path: str, classifier, *,
                               temp_root: str | None = None,
                               max_files: int = _DEFAULT_MAX_FILES,
                               max_total_size: int = _DEFAULT_MAX_TOTAL_SIZE) -> list[dict]:
    """Classify every extracted file with ``classifier(path, inner_path)``.

    The callback is deliberately injected so GUI and headless callers can use
    their existing rule or AI classifier without making archive indexing depend
    on a provider.  Results contain the archive path, breadcrumb path, and the
    callback's classification payload.
    """
    if not callable(classifier):
        raise TypeError("classifier must be callable")
    archive_path = os.path.abspath(path)
    results = []
    with extracted_archive(archive_path, temp_root=temp_root,
                           max_files=max_files, max_total_size=max_total_size) as root:
        for child in sorted(Path(root).rglob("*")):
            if not child.is_file():
                continue
            inner_path = child.relative_to(root).as_posix()
            results.append({
                "archive_path": archive_path,
                "inner_path": inner_path,
                "name": child.name,
                "classification": classifier(str(child), inner_path),
            })
    return results


def repack_archive(extracted_root: str, destination: str, *,
                   format: str | None = None) -> str:
    """Safely repackage an extracted tree using an atomic destination write.

    ZIP and TAR variants are supported by the standard library.  7z is
    supported when py7zr is installed; RAR is intentionally read-only because
    rarfile does not provide a portable writer.  Existing destinations are
    never overwritten.
    """
    root = os.path.abspath(extracted_root)
    if not os.path.isdir(root):
        raise ArchiveExtractionError(f"Extraction directory not found: {extracted_root}")
    destination = os.path.abspath(destination)
    if os.path.exists(destination):
        raise FileExistsError(destination)
    os.makedirs(os.path.dirname(destination) or ".", exist_ok=True)
    lower = (format or destination).lower().lstrip(".")
    if lower in {"rar"}:
        raise ArchiveExtractionError("RAR archives are read-only and cannot be repacked")
    if lower.endswith(".tar.gz") or lower.endswith(".tgz") or lower == "tar.gz":
        tar_mode = "w:gz"
    elif lower.endswith(".tar.bz2") or lower.endswith(".tbz2") or lower == "tar.bz2":
        tar_mode = "w:bz2"
    elif lower.endswith(".tar.xz") or lower.endswith(".txz") or lower == "tar.xz":
        tar_mode = "w:xz"
    elif lower.endswith(".tar") or lower == "tar":
        tar_mode = "w"
    elif lower.endswith(".7z") or lower == "7z":
        tar_mode = None
    else:
        lower = "zip"
        tar_mode = None

    fd, temp_path = tempfile.mkstemp(
        prefix=".unifile-repack-", suffix=".tmp", dir=os.path.dirname(destination) or ".")
    os.close(fd)
    try:
        if lower == "7z" or lower.endswith(".7z"):
            try:
                import py7zr
            except ImportError as exc:
                raise ArchiveExtractionError(
                    "7z repacking requires the optional py7zr dependency"
                ) from exc
            with py7zr.SevenZipFile(temp_path, "w") as archive:
                archive.writeall(root, arcname="")
        elif tar_mode:
            import tarfile
            with tarfile.open(temp_path, tar_mode) as archive:
                archive.add(root, arcname="", recursive=True)
        else:
            import zipfile
            with zipfile.ZipFile(temp_path, "w", zipfile.ZIP_DEFLATED) as archive:
                for child in sorted(Path(root).rglob("*")):
                    archive.write(child, child.relative_to(root).as_posix())
        os.replace(temp_path, destination)
    finally:
        try:
            os.remove(temp_path)
        except FileNotFoundError:
            pass
    return destination


def archive_breadcrumb(entry: ArchiveEntry) -> str:
    """Return the user-facing ``inner (inside archive)`` breadcrumb."""
    archive_name = os.path.basename(entry.archive_path)
    return f"{entry.name} (inside {archive_name})"


def _default_archive_classifier(_file_path: str, inner_path: str) -> dict:
    """Classify an archive member with AI when available, then fall back locally."""
    from unifile.classifier import tiered_classify

    local_result = tiered_classify(Path(inner_path).stem)
    try:
        from unifile.ai_providers import ProviderChain
        from unifile.categories import get_all_category_names
        from unifile.ollama import _build_llm_system_prompt

        prompt = (
            "Classify this extracted archive member into exactly one category.\n"
            f"Archive member path: {inner_path}\n"
            f"Filename: {Path(inner_path).name}\n"
            f"Extension: {Path(inner_path).suffix or '(none)'}\n"
            "Respond only with JSON containing category, confidence, and detail."
        )
        raw, provider = ProviderChain().classify(
            prompt, system=_build_llm_system_prompt())
        match = re.search(r"\{.*\}", raw or "", re.DOTALL)
        data = json.loads(match.group(0) if match else raw)
        category = str(data.get("category", "")).strip()
        if category not in get_all_category_names():
            return {
                "category": local_result.get("category"),
                "confidence": local_result.get("confidence", 0),
                "method": local_result.get("method", ""),
                "detail": local_result.get("detail", ""),
            }
        return {
            "category": category,
            "confidence": max(0, min(100, int(data.get("confidence", 0)))),
            "method": f"llm:{provider or 'provider'}",
            "detail": str(data.get("detail", "")),
        }
    except Exception:
        pass
    return {
        "category": local_result.get("category"),
        "confidence": local_result.get("confidence", 0),
        "method": local_result.get("method", ""),
        "detail": local_result.get("detail", ""),
    }


# ── Data classes ──────────────────────────────────────────────────────────────

@dataclass
class ArchiveEntry:
    """One file inside an archive."""
    archive_path: str       # absolute path to the container archive
    inner_path: str         # path inside the archive (forward-slash separated)
    name: str               # filename without directory
    size: int               # uncompressed size in bytes (0 if unknown)
    is_dir: bool = False


@dataclass
class ArchiveScanResult:
    """Result of scanning one archive file."""
    archive_path: str
    entries: list[ArchiveEntry] = field(default_factory=list)
    error: str = ""
    elapsed: float = 0.0
    classifications: list[dict] = field(default_factory=list)
    semantic_indexed: int = 0


# ── Database ──────────────────────────────────────────────────────────────────

def _get_db() -> sqlite3.Connection:
    os.makedirs(_APP_DATA_DIR, exist_ok=True)
    conn = connect_sqlite(_DB_PATH, check_same_thread=False)
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS archive_meta (
            path        TEXT NOT NULL,
            mtime       REAL NOT NULL,
            size        INTEGER NOT NULL,
            scanned_at  REAL NOT NULL,
            error       TEXT,
            PRIMARY KEY (path)
        );
        CREATE TABLE IF NOT EXISTS archive_entries (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            archive_id  TEXT NOT NULL,
            inner_path  TEXT NOT NULL,
            name        TEXT NOT NULL,
            size        INTEGER NOT NULL DEFAULT 0,
            is_dir      INTEGER NOT NULL DEFAULT 0,
            FOREIGN KEY (archive_id) REFERENCES archive_meta(path)
        );
        CREATE INDEX IF NOT EXISTS idx_entries_archive
            ON archive_entries(archive_id);
        CREATE INDEX IF NOT EXISTS idx_entries_name
            ON archive_entries(name COLLATE NOCASE);
    """)
    conn.commit()
    return conn


_db_conn: sqlite3.Connection | None = None
_db_init_lock = threading.Lock()
_db_operation_lock = threading.RLock()


def _db() -> sqlite3.Connection:
    global _db_conn
    if _db_conn is not None:
        return _db_conn
    with _db_init_lock:
        if _db_conn is None:
            _db_conn = _get_db()
        return _db_conn


# ── Archive readers ───────────────────────────────────────────────────────────

def _read_zip(path: str) -> list[ArchiveEntry]:
    entries = []
    with _open_zip(path) as zf:
        for info in zf.infolist():
            entries.append(ArchiveEntry(
                archive_path=path,
                inner_path=info.filename,
                name=os.path.basename(info.filename.rstrip("/")),
                size=info.file_size,
                is_dir=info.filename.endswith("/"),
            ))
    return entries


def _read_7z(path: str) -> list[ArchiveEntry]:
    try:
        import py7zr
    except ImportError as exc:
        raise ArchiveExtractionError("Reading 7z files needs the py7zr package") from exc
    entries = []
    with py7zr.SevenZipFile(path, mode="r") as zf:
        for info in zf.list():
            entries.append(ArchiveEntry(
                archive_path=path,
                inner_path=info.filename,
                name=os.path.basename(info.filename),
                size=info.uncompressed or 0,
                is_dir=info.is_directory,
            ))
    return entries


def _read_rar(path: str) -> list[ArchiveEntry]:
    entries = []
    with _open_rar(path) as rf:
        for info in rf.infolist():
            entries.append(ArchiveEntry(
                archive_path=path,
                inner_path=info.filename,
                name=os.path.basename(info.filename),
                size=info.file_size,
                is_dir=info.is_dir(),
            ))
    return entries


def _read_tar(path: str) -> list[ArchiveEntry]:
    entries = []
    # A compressed tar has to be unpacked to list it. One that isn't can't hold more than its own size.
    packed = os.path.getsize(path)
    max_files = max(_DEFAULT_MAX_FILES, packed // tarfile.BLOCKSIZE)
    max_total_size = max(_DEFAULT_MAX_TOTAL_SIZE, packed)
    total_size = 0
    with _open_tar(path) as tf:
        for member in _tar_members(tf, max_total_size):
            total_size += member.size
            _validate_limits(len(entries) + 1, total_size, max_files=max_files, max_total_size=max_total_size)
            entries.append(ArchiveEntry(
                archive_path=path,
                inner_path=member.name,
                name=os.path.basename(member.name),
                size=member.size,
                is_dir=member.isdir(),
            ))
    return entries


def _read_archive(path: str) -> list[ArchiveEntry]:
    """Dispatch to the appropriate reader based on file extension."""
    lower = path.lower()
    if lower.endswith(".zip"):
        return _read_zip(path)
    if lower.endswith(".7z"):
        return _read_7z(path)
    if lower.endswith(".rar"):
        return _read_rar(path)
    if any(lower.endswith(ext) for ext in
           (".tar", ".tgz", ".tar.gz", ".tbz2", ".tar.bz2", ".txz", ".tar.xz")):
        return _read_tar(path)
    return []


def _is_archive(path: str) -> bool:
    lower = path.lower()
    return any(lower.endswith(ext) for ext in _SUPPORTED_EXTENSIONS)


# ── Cache helpers ─────────────────────────────────────────────────────────────

def _is_cached(conn: sqlite3.Connection, path: str) -> bool:
    """Return True if the archive is already indexed and still fresh.

    One that couldn't be read is tried again. Older versions didn't note that, so neither does an empty list count.
    """
    try:
        st = os.stat(path)
    except OSError:
        return False
    row = conn.execute(
        "SELECT mtime, size FROM archive_meta WHERE path = ? AND error IS NULL "
        "AND EXISTS (SELECT 1 FROM archive_entries WHERE archive_id = path)", (path,)
    ).fetchone()
    if not row:
        return False
    return row[0] == st.st_mtime and row[1] == st.st_size


def _cache_result(conn: sqlite3.Connection, result: ArchiveScanResult) -> None:
    path = result.archive_path
    try:
        st = os.stat(path)
        mtime, size = st.st_mtime, st.st_size
    except OSError:
        mtime, size = 0.0, 0

    conn.execute("DELETE FROM archive_entries WHERE archive_id = ?", (path,))
    conn.execute(
        "INSERT OR REPLACE INTO archive_meta (path, mtime, size, scanned_at, error) "
        "VALUES (?, ?, ?, ?, ?)",
        (path, mtime, size, time.time(), result.error or None),
    )
    conn.executemany(
        "INSERT INTO archive_entries (archive_id, inner_path, name, size, is_dir) "
        "VALUES (?, ?, ?, ?, ?)",
        [(path, e.inner_path, e.name, e.size, int(e.is_dir))
         for e in result.entries],
    )
    conn.commit()


# ── Public API ────────────────────────────────────────────────────────────────

def scan_file(path: str, *, force: bool = False) -> ArchiveScanResult:
    """Index a single archive file.

    Args:
        path:  Absolute path to the archive.
        force: Re-index even if a fresh cache entry exists.

    Returns an :class:`ArchiveScanResult`.
    """
    path = os.path.abspath(path)
    if is_placeholder_file(path):  # opening it would download it
        return ArchiveScanResult(archive_path=path, entries=[], error="It's only in the cloud.")
    conn = _db()

    with _db_operation_lock:
        if not force and _is_cached(conn, path):
            # Return cached entries
            rows = conn.execute(
                "SELECT inner_path, name, size, is_dir FROM archive_entries "
                "WHERE archive_id = ?", (path,)
            ).fetchall()
            entries = [ArchiveEntry(path, r[0], r[1], r[2], bool(r[3])) for r in rows]
            return ArchiveScanResult(archive_path=path, entries=entries)

    t0 = time.monotonic()
    error = ""
    entries: list[ArchiveEntry] = []
    try:
        entries = _read_archive(path)
    except Exception as exc:
        error = str(exc)

    result = ArchiveScanResult(
        archive_path=path,
        entries=entries,
        error=error,
        elapsed=time.monotonic() - t0,
    )
    with _db_operation_lock:
        _cache_result(conn, result)
    return result


def scan_directory(
    directory: str,
    *,
    recursive: bool = True,
    force: bool = False,
    progress_callback=None,
) -> list[ArchiveScanResult]:
    """Scan all archives in a directory.

    Args:
        directory:         Root directory to scan.
        recursive:         Whether to descend into subdirectories.
        force:             Re-index even if cached entries exist.
        progress_callback: Optional callable(scanned: int, total: int, path: str)
                           called after each archive is indexed.

    Returns a list of :class:`ArchiveScanResult`, one per archive found.
    """
    archives = []
    if recursive:
        for root, _dirs, files in os.walk(directory):
            for fname in files:
                full = os.path.join(root, fname)
                if _is_archive(full):
                    archives.append(full)
    else:
        for entry in os.scandir(directory):
            if entry.is_file() and _is_archive(entry.path):
                archives.append(entry.path)

    results: list[ArchiveScanResult] = []
    total = len(archives)
    for i, archive in enumerate(archives):
        result = scan_file(archive, force=force)
        results.append(result)
        if progress_callback:
            try:
                progress_callback(i + 1, total, archive)
            except Exception:
                pass

    return results


def search(
    query: str,
    *,
    directory: str | None = None,
    limit: int = 200,
) -> list[ArchiveEntry]:
    """Search the index for files whose name contains *query*.

    Args:
        query:     Case-insensitive substring to match against entry names.
        directory: If set, restrict results to archives inside this directory.
        limit:     Maximum number of results to return.

    Returns a list of :class:`ArchiveEntry`.
    """
    conn = _db()
    with _db_operation_lock:
        if directory:
            directory = os.path.abspath(directory)
            rows = conn.execute(
                "SELECT archive_id, inner_path, name, size, is_dir "
                "FROM archive_entries "
                "WHERE name LIKE ? AND archive_id LIKE ? "
                "AND is_dir = 0 LIMIT ?",
                (f"%{query}%", f"{directory}%", limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT archive_id, inner_path, name, size, is_dir "
                "FROM archive_entries "
                "WHERE name LIKE ? AND is_dir = 0 LIMIT ?",
                (f"%{query}%", limit),
            ).fetchall()
    return [ArchiveEntry(r[0], r[1], r[2], r[3], bool(r[4])) for r in rows]


def get_archive_entries(archive_path: str) -> list[ArchiveEntry]:
    """Return all indexed entries for a specific archive (from cache if available)."""
    return scan_file(archive_path).entries


def index_semantic_entries(entries, classifications=None, *, semantic_index=None) -> int:
    """Best-effort index of archive members in the shared semantic index.

    The archive listing remains authoritative and usable without Ollama.  If
    embeddings are unavailable this returns zero without turning a successful
    lexical archive scan into an error.
    """
    entries = list(entries or [])
    if not entries:
        return 0
    owns_index = semantic_index is None
    if semantic_index is None:
        try:
            from unifile.semantic import SemanticIndex
            semantic_index = SemanticIndex()
            if not semantic_index.is_available():
                semantic_index.close()
                return 0
        except Exception:
            return 0
    classification_by_path = {
        item.get("inner_path"): item.get("classification")
        for item in (classifications or [])
        if isinstance(item, dict)
    }
    payloads = []
    for entry in entries:
        inner_path = getattr(entry, "inner_path", "")
        classification = classification_by_path.get(inner_path)
        description = ""
        if isinstance(classification, dict):
            description = " ".join(
                str(value) for key, value in classification.items()
                if key not in {"detail", "raw"} and value not in (None, "")
            )
        payloads.append({
            "archive_path": getattr(entry, "archive_path", ""),
            "inner_path": inner_path,
            "name": getattr(entry, "name", ""),
            "size": getattr(entry, "size", 0),
            "description": description,
        })
    try:
        return semantic_index.index_archive_entries(payloads)
    except Exception:
        return 0
    finally:
        if owns_index:
            semantic_index.close()


def index_stats() -> dict:
    """Return statistics about the current index."""
    conn = _db()
    with _db_operation_lock:
        n_archives = conn.execute("SELECT COUNT(*) FROM archive_meta").fetchone()[0]
        n_entries = conn.execute(
            "SELECT COUNT(*) FROM archive_entries WHERE is_dir=0"
        ).fetchone()[0]
        errors = conn.execute(
            "SELECT COUNT(*) FROM archive_meta WHERE error IS NOT NULL"
        ).fetchone()[0]
    return {
        "indexed_archives": n_archives,
        "indexed_files": n_entries,
        "errors": errors,
    }


def clear_index() -> None:
    """Wipe the entire archive index."""
    conn = _db()
    with _db_operation_lock:
        conn.execute("DELETE FROM archive_entries")
        conn.execute("DELETE FROM archive_meta")
        conn.commit()


# ── QThread worker for GUI use ────────────────────────────────────────────────

try:
    from PyQt6.QtCore import QThread
    from PyQt6.QtCore import pyqtSignal as Signal

    class ArchiveIndexWorker(QThread):
        """Background worker that indexes archives in a directory.

        Signals:
            progress(int, int, str)   -- (scanned, total, current_archive_path)
            finished(list)            -- list of ArchiveScanResult
            error(str)                -- error message if the scan fails entirely
        """
        progress = Signal(int, int, str)
        finished = Signal(list)
        error    = Signal(str)

        def __init__(self, directory: str, *, recursive: bool = True,
                     force: bool = False, mode: str = "index",
                     classifier=None, parent=None):
            super().__init__(parent)
            self._directory = directory
            self._recursive = recursive
            self._force = force
            self._mode = mode
            self._classifier = classifier

        def run(self) -> None:
            try:
                results = scan_directory(
                    self._directory,
                    recursive=self._recursive,
                    force=self._force,
                    progress_callback=lambda scanned, total, path:
                        self.progress.emit(scanned, total, path),
                )
                if self._mode == "extract":
                    classifier = self._classifier or _default_archive_classifier
                    for result in results:
                        if result.error:
                            continue
                        try:
                            result.classifications = classify_extracted_archive(
                                result.archive_path, classifier)
                        except Exception as exc:
                            result.error = str(exc)
                semantic_index = None
                try:
                    from unifile.semantic import SemanticIndex
                    semantic_index = SemanticIndex()
                    if not semantic_index.is_available():
                        semantic_index.close()
                        semantic_index = None
                except Exception:
                    semantic_index = None
                if semantic_index is not None:
                    try:
                        for result in results:
                            if not result.error:
                                result.semantic_indexed = index_semantic_entries(
                                    result.entries,
                                    result.classifications,
                                    semantic_index=semantic_index,
                                )
                    finally:
                        semantic_index.close()
                self.finished.emit(results)
            except Exception as exc:
                self.error.emit(str(exc))

except ImportError:
    # Headless / no Qt — just skip the worker definition
    pass
