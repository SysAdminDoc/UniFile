"""UniFile -- folder rules: what is known about one file, read only when asked for."""
from __future__ import annotations

import os
import re
import stat
import zipfile
import zlib
from collections.abc import Callable
from datetime import datetime
from decimal import Decimal
from functools import cached_property
from typing import Any
from urllib.parse import urlsplit

from unifile.cloud_storage import is_placeholder_file
from unifile.folder_rules.receipts import Receipt, read_receipt
from unifile.folder_rules.tokens import Uncertain
from unifile.ocr import PAGES, FileText, NotRead, OcrError, file_text

# kind -> (label, extensions). A file can have several kinds: a PDF is also a document.
_PDF = {"pdf"}
_SHEET = {"xls", "xlsx", "xlsm", "xlsb", "ods", "csv", "tsv", "numbers"}
_SLIDES = {"ppt", "pptx", "pptm", "pps", "ppsx", "odp", "key"}
_TEXT = {"txt", "md", "log", "rtf", "nfo", "ini", "json", "xml", "yaml", "yml"}
_RAW = {"cr2", "cr3", "nef", "arw", "dng", "orf", "rw2", "raf", "pef", "srw"}
KINDS: dict[str, tuple[str, set[str]]] = {
    "pdf": ("PDF", _PDF),
    "spreadsheet": ("Spreadsheet", _SHEET),
    "presentation": ("Presentation", _SLIDES),
    "raw": ("Camera raw photo", _RAW),
    "image": ("Image", {"jpg", "jpeg", "png", "gif", "bmp", "webp", "tif", "tiff", "heic", "heif", "avif",
                        "svg", "ico", "psd", "ai", "eps", "xcf"} | _RAW),
    "video": ("Video", {"mp4", "mkv", "mov", "avi", "wmv", "webm", "m4v", "mpg", "mpeg", "flv", "3gp",
                        "mts", "m2ts", "ts", "vob"}),
    "audio": ("Audio", {"mp3", "flac", "wav", "m4a", "aac", "ogg", "opus", "wma", "aiff", "aif", "alac",
                        "mid", "midi"}),
    "archive": ("Archive", {"zip", "7z", "rar", "tar", "gz", "bz2", "xz", "tgz", "zst", "cab"}),
    "disc": ("Disc image", {"iso", "img", "dmg", "vhd", "vhdx"}),
    "program": ("Program or installer", {"exe", "msi", "msix", "appx", "appxbundle", "msixbundle", "apk",
                                         "deb", "rpm", "appimage", "pkg", "com", "scr"}),
    "script": ("Script", {"bat", "cmd", "ps1", "vbs", "vbe", "js", "jse", "wsf", "hta", "sh", "reg", "jar",
                          "py", "pyw", "msc", "cpl"}),
    "code": ("Source code", {"c", "h", "cpp", "hpp", "cs", "java", "kt", "go", "rs", "rb", "php", "swift",
                             "tsx", "jsx", "css", "html", "htm", "sql", "lua", "ipynb"}),
    "ebook": ("E-book", {"epub", "mobi", "azw", "azw3", "fb2", "cbz", "cbr", "djvu"}),
    "font": ("Font", {"ttf", "otf", "woff", "woff2", "ttc"}),
    "email": ("Email", {"eml", "msg", "mbox", "pst"}),
    "model": ("3D model", {"stl", "obj", "fbx", "3mf", "glb", "gltf", "blend", "step", "stp"}),
    "torrent": ("Torrent", {"torrent"}),
    "shortcut": ("Shortcut", {"lnk", "url", "webloc", "desktop"}),
    "document": ("Document", {"doc", "docx", "docm", "odt", "pages", "wpd", "xps"}
                 | _PDF | _SHEET | _SLIDES | _TEXT),
}
# Extensions Windows can run when a file is "opened".
RUNNABLE = KINDS["program"][1] | KINDS["script"][1] | KINDS["shortcut"][1] | {"application", "gadget", "chm", "iso"}

_PART_SPLIT = re.compile(r"[\s_\-.,()\[\]]+")
_DOCX_TEXT_LIMIT = 4 * 1024 * 1024


def split_name(filename: str) -> tuple[str, str]:
    """Split into stem and extension without the dot."""
    stem, ext = os.path.splitext(filename)
    return stem, ext[1:]


def _docx_text(path: str) -> FileText:
    if is_placeholder_file(path):
        raise OcrError("It's only in the cloud, and opening it would download it.")
    try:
        with zipfile.ZipFile(path) as archive, archive.open("word/document.xml") as handle:
            raw = handle.read(_DOCX_TEXT_LIMIT)
    except (OSError, KeyError, zipfile.BadZipFile, zlib.error, RuntimeError, NotImplementedError) as exc:
        raise OcrError("The document can't be opened. It may be damaged or need a password.") from exc
    text = re.sub(r"<[^>]+>", "", raw.decode("utf-8", "replace").replace("</w:p>", "\n"))
    cut = len(raw) == _DOCX_TEXT_LIMIT
    return FileText(text, more=cut, cut=cut)


def _parse_taken(value: Any) -> datetime | None:
    text = str(value or "").strip()
    for pattern in ("%Y:%m:%d %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d", "%Y:%m:%d"):
        try:
            return datetime.strptime(text[:19], pattern)
        except ValueError:
            continue
    return None


class FileFacts:
    """Facts about a file. ``moved_to`` changes where it appears to be, not its contents.

    ``pages`` is how much of a document is read for its text. With ``only_known`` a scan
    that nobody has read yet isn't read now either, and its text is uncertain.
    """

    def __init__(self, path: str, root: str, info: os.stat_result | None = None, *, pages: int = PAGES,
                 cancel: Callable[[], bool] | None = None, only_known: bool = False):
        self.source = path
        self.path = path
        self.root = root
        self.info = info if info is not None else os.stat(path)
        self.pages = pages
        self._cancel = cancel
        self._only_known = only_known
        self._texts: dict[int, FileText | OcrError] = {}
        self._receipts: dict[int, Receipt] = {}

    def moved_to(self, path: str) -> FileFacts:
        clone = FileFacts.__new__(FileFacts)
        clone.__dict__.update(self.__dict__)
        clone.path = path
        clone._origin = getattr(self, "_origin", self)
        return clone

    # Name and location follow the current (possibly planned) path.
    @property
    def filename(self) -> str:
        return os.path.basename(self.path)

    @property
    def stem(self) -> str:
        return split_name(self.filename)[0]

    @property
    def ext(self) -> str:
        return split_name(self.filename)[1].lower()

    @property
    def folder(self) -> str:
        return os.path.dirname(self.path)

    @property
    def parts(self) -> list[str]:
        return [part for part in _PART_SPLIT.split(self.stem) if part]

    @property
    def size(self) -> int:
        return self.info.st_size

    @property
    def kinds(self) -> list[str]:
        return [kind for kind, (_label, exts) in KINDS.items() if self.ext in exts]

    @property
    def kind_label(self) -> str:
        return KINDS[self.kinds[0]][0] if self.kinds else "Other"

    # Dates
    @property
    def modified(self) -> datetime:
        return _when(self.info.st_mtime)

    @property
    def accessed(self) -> datetime:
        return _when(self.info.st_atime)

    @property
    def created(self) -> datetime:
        return _when(birth_time(self.info) or min(self.info.st_ctime, self.info.st_mtime))

    @property
    def taken(self) -> datetime | None:
        return _parse_taken(self.meta.get("date_taken"))

    # Content, always read from the real file and shared by every planned location.
    @property
    def meta(self) -> dict[str, Any]:
        return getattr(self, "_origin", self)._meta

    @property
    def file_text(self) -> FileText:
        """Return the text and where it came from. Raises Uncertain when there's a scan that can't be read."""
        found = self._texts.get(self.pages)  # shared by every planned location, like the receipts
        if found is None:
            try:
                found = self._read_text()
            except OcrError as exc:
                found = exc
            self._texts[self.pages] = found
        if isinstance(found, NotRead):
            raise Uncertain("It wasn't read, because the rest of the rule was enough.")
        if isinstance(found, OcrError):
            raise Uncertain(f"The text in this file isn't known. {found}")
        return found

    @property
    def text(self) -> str:
        return self.file_text.text

    @property
    def goes_on(self) -> bool:
        """Return whether the document has more text than was read."""
        found = self.file_text
        return found.more or self._source_ext == "pdf" and not found.scan and self.meta.get("pages", 0) > self.pages

    @property
    def source_url(self) -> str:
        return getattr(self, "_origin", self)._source_url

    @property
    def site(self) -> str:
        try:
            host = urlsplit(self.source_url).hostname or ""
        except ValueError:
            return ""
        return host[4:] if host.startswith("www.") else host

    # Read off a receipt or an invoice. Raises Uncertain when it could be read two ways.
    @property
    def doc_date(self) -> datetime | None:
        value = self._on_receipt("date")
        return value and datetime(value.year, value.month, value.day)

    @property
    def amount(self) -> Decimal | None:
        return self._on_receipt("amount")

    @property
    def vendor(self) -> str:
        return self._on_receipt("vendor") or ""

    def _on_receipt(self, key: str) -> Any:
        found = getattr(self._receipt, key)
        if found.problem:
            raise Uncertain(found.problem)
        return found.value

    @property
    def _receipt(self) -> Receipt:
        from unifile.engine import text_limit
        if self.pages not in self._receipts:
            found, limit = self.file_text, text_limit(self.pages)
            self._receipts[self.pages] = read_receipt(found.text[:limit], cut_off=self.goes_on or len(found.text) >= limit)
        return self._receipts[self.pages]

    @cached_property
    def _source_ext(self) -> str:
        return split_name(self.source)[1].lower()

    @cached_property
    def _meta(self) -> dict[str, Any]:
        from unifile import metadata as md

        # The per-format readers are called directly: the combined extractor also
        # starts a PowerShell process for every file, which is far too slow here.
        reader = md.MetadataExtractor
        dotted = "." + self._source_ext
        for exts, method in (
            (md._META_IMAGE_EXTS, "_extract_image"), (md._META_AUDIO_EXTS, "_extract_audio"),
            (md._META_VIDEO_EXTS, "_extract_video"), (md._META_PDF_EXTS, "_extract_pdf"),
            (md._META_DOCX_EXTS, "_extract_docx"), (md._META_XLSX_EXTS, "_extract_xlsx"),
            (md._META_PPTX_EXTS, "_extract_pptx"),
        ):
            if dotted in exts:
                try:
                    return getattr(reader, method)(self.source) or {}
                except Exception:  # damaged files must read as "no details", never stop a run
                    return {}
        return {}

    def _read_text(self) -> FileText:
        if self._source_ext == "docx":
            return _docx_text(self.source)
        return file_text(self.source, pages=self.pages, cancel=self._cancel, only_known=self._only_known,
                         every_picture=True)

    @cached_property
    def _source_url(self) -> str:
        from unifile.metadata import _read_zone_identifier_url
        return _read_zone_identifier_url(self.source)

    def detail(self, key: str) -> str:
        """Return one metadata value as text, or an empty string."""
        value = self.meta.get(key)
        if isinstance(value, list | tuple):
            value = value[0] if value else ""
        return "" if value is None else str(value).strip()


def _when(timestamp: float) -> datetime:
    try:
        return datetime.fromtimestamp(timestamp)
    except (OSError, OverflowError, ValueError):
        return datetime(1980, 1, 1)


def birth_time(info: os.stat_result) -> float:
    """Return when a file was created, or 0 where the system doesn't record it."""
    return getattr(info, "st_birthtime", info.st_ctime if os.name == "nt" else 0.0)


def is_hidden(name: str, info: os.stat_result) -> bool:
    attributes = getattr(info, "st_file_attributes", 0)
    return name.startswith(".") or bool(attributes & (stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM))
