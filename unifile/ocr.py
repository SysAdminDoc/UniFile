"""UniFile -- read the text in pictures and scanned PDFs. Nothing leaves this computer.

Windows has its own text recognition. Other systems use RapidOCR, whose models come
inside its package, or Tesseract. The rest of the app calls ``file_text``.

A page is read once. Its text is remembered by the content of the file, so a renamed or
moved file isn't read again and a changed one is.
"""
from __future__ import annotations

import csv
import hashlib
import importlib.util
import io
import locale
import logging
import math
import os
import shutil
import sqlite3
import statistics
import subprocess
import sys
import threading
import time
import unicodedata
import zlib
from collections import OrderedDict
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import lru_cache
from itertools import pairwise
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple, Protocol

from unifile.cloud_storage import is_placeholder_file
from unifile.config import _APP_DATA_DIR
from unifile.sqlite_policy import connect_sqlite

if TYPE_CHECKING:
    from PIL.Image import Image

logger = logging.getLogger(__name__)

IMAGE_EXTS = frozenset({".png", ".jpg", ".jpeg", ".jfif", ".tif", ".tiff", ".bmp", ".webp", ".gif", ".heic", ".heif",
                        ".avif"})
SCAN_EXTS = IMAGE_EXTS | {".pdf"}
PAGES = 3  # how many pages of a document are read unless somebody asks for more
MAX_PAGES = 200
PAGE_CHARS = 8192
# Letters are read best when a page is about this many pixels long.
_SHORTEST, _LONGEST = 2000, 3200
_MOST_ENLARGED = 4
_PDF_SIDE = 2400
_TALL = 2.5  # a receipt or a screenshot longer than this many times its width is read in pieces
_STAMP = 200  # a page with a large picture and fewer letters than this is a scan with something stamped on it
_LARGE = 1 / 3  # how much of a page pictures have to cover to be more than a logo
_PDF_SCALE = 300 / 72
_TESSERACT_SECONDS = 120
_READING = 2  # part of the cache key. Raise it when pages are prepared or put together differently.


class OcrError(Exception):
    """The text couldn't be read. The message says why in plain words."""


class OcrMissing(OcrError):
    """Nothing on this computer can read scans, or not in that language."""


class NotRead(OcrError):
    """The text isn't known yet, and the caller didn't want it read now."""


class OcrStopped(Exception):
    """The caller asked to stop."""


class Word(NamedTuple):
    """A word or a phrase and its place on the level page. ``middle`` is the height of its center."""
    text: str
    left: float
    middle: float
    width: float
    height: float


class Engine(Protocol):
    key: str
    label: str

    def problem(self) -> str:
        """Return why this engine can't be used, or an empty string."""

    def languages(self) -> list[str]:
        """Return the languages it can read, the user's own first."""

    def read(self, image: Image, language: str) -> list[Word]: ...


@dataclass(frozen=True)
class FileText:
    text: str = ""
    scan: bool = False  # it was read off a picture
    more: bool = False  # the file has more text than this
    cut: bool = False  # even the pages that were read have more
    fresh: bool = False  # a page was read just now, and not only looked up


# Engines ---------------------------------------------------------------------
class WindowsOcr:
    """The text recognition that's part of Windows."""
    key, label = "windows", "Windows"

    def __init__(self) -> None:
        self._start = threading.Lock()
        self._thread: ThreadPoolExecutor | None = None

    def close(self) -> None:
        with self._start:
            if self._thread is not None:
                self._thread.shutdown()
                self._thread = None

    def _call(self, work: Callable[..., Any], *args: Any) -> Any:
        # Waiting for WinRT isn't allowed on every thread, and never on a window's. This one is only for that.
        with self._start:
            if self._thread is None:
                from winrt.runtime import ApartmentType, init_apartment
                self._thread = ThreadPoolExecutor(1, "windows-ocr", init_apartment, (ApartmentType.MULTI_THREADED,))
        return self._thread.submit(work, *args).result()

    def problem(self) -> str:
        try:
            if self.languages():
                return ""
        except ImportError:
            return "The part of UniFile that uses Windows text recognition isn't installed."
        except Exception as exc:  # WinRT reports everything as OSError or RuntimeError
            return f"Windows text recognition didn't start: {exc}"
        return ("Windows can't read text in any of your languages yet. Add one under "
                "Settings > Time & language > Language & region.")

    def languages(self) -> list[str]:
        return self._call(self._languages)

    @staticmethod
    def _languages() -> list[str]:
        from winrt.windows.media.ocr import OcrEngine
        own = OcrEngine.try_create_from_user_profile_languages()
        tags = [own.recognizer_language.language_tag] if own else []
        return list(dict.fromkeys(tags + [item.language_tag for item in OcrEngine.available_recognizer_languages]))

    def read(self, image: Image, language: str) -> list[Word]:
        return self._call(self._read, image, language)

    @staticmethod
    def _read(image: Image, language: str) -> list[Word]:
        from winrt.windows.globalization import Language
        from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
        from winrt.windows.media.ocr import OcrEngine
        engine = OcrEngine.try_create_from_language(Language(language))
        if engine is None:
            raise OcrMissing(_no_language("Windows", language))
        most, width = OcrEngine.max_image_dimension, image.width
        if max(image.size) > most:
            image = image.copy()
            image.thumbnail((most, most))
        scale = width / image.width
        bitmap = SoftwareBitmap(BitmapPixelFormat.GRAY8, image.width, image.height)
        bitmap.copy_from_buffer(image.tobytes())
        words = []
        for line in engine.recognize_async(bitmap).get().lines:
            for word in line.words:
                box = word.bounding_rect
                words.append(Word(word.text, *(
                    scale * value for value in (box.x, box.y + box.height / 2, box.width, box.height))))
        return words


class RapidOcr:
    """RapidOCR with the models from its own package. It reads Latin and Greek letters, Chinese and Japanese."""
    key, label = "rapidocr", "RapidOCR"
    _MODELS = {"Det": "PP-OCRv6_det_small.onnx", "Rec": "PP-OCRv6_rec_small.onnx",
               "Cls": "ch_ppocr_mobile_v2.0_cls_mobile.onnx"}

    def __init__(self) -> None:
        self._turn = threading.Lock()
        self._model: Any = None

    @classmethod
    def _files(cls) -> dict[str, Path] | None:
        """Return the model files. RapidOCR downloads a missing one by itself, and that must not happen."""
        found = importlib.util.find_spec("rapidocr")
        if found is None or not found.origin or importlib.util.find_spec("onnxruntime") is None:
            return None
        files = {part: Path(found.origin).parent / "models" / name for part, name in cls._MODELS.items()}
        return files if all(file.is_file() for file in files.values()) else None

    def problem(self) -> str:
        return "" if self._files() else 'RapidOCR isn\'t installed. Run: pip install "unifile[ocr]"'

    def languages(self) -> list[str]:
        return ["all"]

    def read(self, image: Image, language: str) -> list[Word]:
        import numpy
        with self._turn:
            if self._model is None:
                from rapidocr import RapidOCR
                files = self._files()
                if files is None:
                    raise OcrMissing(self.problem())
                self._model = RapidOCR(params={
                    "Global.log_level": "error", **{f"{part}.model_path": str(file) for part, file in files.items()},
                    # Its threads keep a processor busy even while they wait, and this runs in the background.
                    "EngineConfig.onnxruntime.intra_op_num_threads": 1,
                    "EngineConfig.onnxruntime.inter_op_num_threads": 1})
            found = self._model(numpy.asarray(image.convert("RGB")))
        return [] if found.boxes is None else _level(found.txts, found.boxes)


class TesseractOcr:
    """The Tesseract program, if somebody installed it."""
    key, label = "tesseract", "Tesseract"
    _OWN = {"en": "eng", "de": "deu", "fr": "fra", "es": "spa", "it": "ita", "nl": "nld", "pt": "por"}

    @staticmethod
    def _run(*args: str, **options: Any) -> bytes:
        try:
            done = subprocess.run(["tesseract", *args], capture_output=True, timeout=_TESSERACT_SECONDS, check=False,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), **options)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise OcrError(f"Tesseract didn't answer: {exc}") from exc
        if done.returncode:
            raise OcrError("Tesseract stopped: " + done.stderr.decode("utf-8", "replace").strip()[-200:])
        return done.stdout

    def problem(self) -> str:
        if not shutil.which("tesseract"):
            return "The Tesseract program isn't installed, or it isn't on the PATH."
        try:
            return "" if self.languages() else "Tesseract is installed without any languages."
        except OcrError as exc:
            return str(exc)

    def languages(self) -> list[str]:
        lines = self._run("--list-langs").decode("utf-8", "replace").splitlines()
        found = [line.strip() for line in lines[1:] if line.strip() not in ("", "osd", "equ")]
        own = self._OWN.get((locale.getlocale()[0] or "")[:2].lower(), "eng")
        return sorted(found, key=lambda tag: (tag != own, tag != "eng", tag))

    def read(self, image: Image, language: str) -> list[Word]:
        picture = io.BytesIO()
        image.save(picture, "PNG")
        table = self._run("stdin", "stdout", "-l", language, "tsv", input=picture.getvalue()).decode("utf-8", "replace")
        words = []
        for row in csv.DictReader(io.StringIO(table), delimiter="\t", quoting=csv.QUOTE_NONE):
            if row["level"] == "5" and (row["text"] or "").strip():
                left, top, width, height = (float(row[key]) for key in ("left", "top", "width", "height"))
                words.append(Word(row["text"].strip(), left, top + height / 2, width, height))
        return words


_OTHERS: tuple[Engine, ...] = (RapidOcr(), TesseractOcr())
ENGINES: dict[str, Engine] = {
    item.key: item for item in ((WindowsOcr(), *_OTHERS) if sys.platform == "win32" else _OTHERS)}


def _no_language(label: str, language: str) -> str:
    return f'{label} can\'t read text in "{language}" on this computer. Install that language or choose another one.'


@lru_cache(maxsize=32)
def choose(engine: str = "auto", language: str = "") -> tuple[Engine, str]:
    """Return the engine and the language to use. Raises OcrMissing with what can be done about it."""
    problems = []
    for item in ENGINES.values() if engine == "auto" else [ENGINES[engine]]:
        problem = item.problem()
        if not problem:
            known = item.languages()
            if not language or language in known:
                return item, language or known[0]
            problem = _no_language(item.label, language)
        problems.append(problem)
    raise OcrMissing(problems[0])


# Words to lines ----------------------------------------------------------------
def _level(texts: Iterable[str], corners: Iterable[Any]) -> list[Word]:
    """Turn boxes from a crooked photo into words on a level page."""
    boxes = [[(float(x), float(y)) for x, y in box] for box in corners]
    if not boxes:
        return []
    angle = statistics.median(math.atan2(box[1][1] - box[0][1], box[1][0] - box[0][0]) for box in boxes)
    cos, sin = math.cos(angle), math.sin(angle)
    words = []
    for text, box in zip(texts, boxes, strict=True):
        across = [x * cos + y * sin for x, y in box]
        down = [y * cos - x * sin for x, y in box]
        words.append(Word(text, min(across), statistics.mean(down), max(across) - min(across), max(down) - min(down)))
    return words


def _joined_up(before: str, after: str) -> bool:
    """Tell whether two pieces belong to a script that has no spaces between words."""
    return all(unicodedata.east_asian_width(char) in "WF" and "HANGUL" not in unicodedata.name(char, "")
               for char in (before[-1], after[0]))


def lines_of(words: Iterable[Word]) -> str:
    """Put words back in lines, the way they stand on the page.

    A receipt is read as a column of items and then a column of prices, and a price says
    nothing without its item. So what stands side by side becomes one line, a wide gap
    stays wide, and an empty line stays empty.
    """
    rows: list[list[Word]] = []
    for word in sorted((word for word in words if word.text), key=lambda word: word.middle):
        if rows:
            middle = statistics.mean(other.middle for other in rows[-1])
            if word.middle - middle <= max(word.height, *(other.height for other in rows[-1])) / 2:
                rows[-1].append(word)
                continue
        rows.append([word])
    lines, bottom = [], None
    for row in rows:
        row.sort(key=lambda word: word.left)
        line = row[0].text
        for before, word in pairwise(row):
            wide = word.left - before.left - before.width > 1.5 * max(before.height, word.height)
            line += ("   " if wide else "" if _joined_up(before.text, word.text) else " ") + word.text
        height = statistics.median(word.height for word in row)
        middle = statistics.mean(word.middle for word in row)
        if bottom is not None and middle - height / 2 - bottom > 1.5 * height:
            lines.append("")
        bottom = middle + height / 2
        lines.append(line)
    return "\n".join(lines)


# Pages ---------------------------------------------------------------------------
_PDFIUM = threading.Lock()  # PDFium works for one thread at a time


def _is_tall(width: float, height: float) -> bool:
    return height > _TALL * width


def _length_at_once(size: tuple[float, float]) -> float:
    """Return how long the part of a page is that's read at once."""
    return 2 * size[0] if _is_tall(*size) else max(size)


def _too_wide(size: tuple[float, float], scale: float, least: float) -> None:
    if size[0] > _TALL * size[1] and scale < least:
        raise OcrError("The picture is too wide to read.")


def _count_letters(text: str) -> int:
    return sum(not char.isspace() for char in text)


def _is_scan(page: Any, every_picture: bool) -> bool:
    """Tell whether a page of a PDF says more than its own text does.

    One with plenty of text only does with *every_picture*, and not when a scanner put that text there, out of sight.
    """
    from pypdfium2 import raw
    words = page.get_textpage()
    letters = _count_letters(words.get_text_bounded())
    if letters >= _STAMP:
        if not every_picture:
            return False
        hidden = sum(_count_letters(item.extract()) for item in page.get_objects([raw.FPDF_PAGEOBJ_TEXT], textpage=words)
                     if raw.FPDFTextObj_GetTextRenderMode(item) == raw.FPDF_TEXTRENDERMODE_INVISIBLE)
        if hidden >= _STAMP:
            return False
    large, covered = page.get_width() * page.get_height() * _LARGE, 0.0
    for item in page.get_objects():
        if item.type == raw.FPDF_PAGEOBJ_IMAGE:
            left, bottom, right, top = item.get_bounds()
            covered += (right - left) * (top - bottom)
        if covered >= large or not letters and item.type != raw.FPDF_PAGEOBJ_TEXT:
            return True
    return False


def _own_pages(path: str, pages: int, every_picture: bool) -> dict[int, tuple[str, bool, bool]] | None:
    """The own text of the pages of a PDF, and whether each is the last and a scan. None when no page is a scan."""
    try:
        import pypdfium2
        from pdfminer.high_level import extract_text
        with _PDFIUM:
            document = pypdfium2.PdfDocument(path)
            try:
                count = len(document)
                scans = {number for number in range(min(pages, count)) if _is_scan(document[number], every_picture)}
            finally:
                document.close()
        if not scans:
            return None
        return {number: (extract_text(path, page_numbers=[number]).strip()[:PAGE_CHARS], number + 1 == count, number in scans)
                for number in range(min(pages, count))}
    except Exception as exc:  # whatever a damaged file sets off. Its text was found, and that has to do.
        logger.info("Couldn't look for scanned pages: %s", exc)
        return None


def _check_pictures(page: Any) -> None:
    """Raise when a picture on a page of a PDF is damaged. PDFium draws what's missing in white or gray."""
    from PIL import Image
    from pypdfium2 import raw
    for item in page.get_objects(filter=[raw.FPDF_PAGEOBJ_IMAGE]):
        left, bottom, right, top = item.get_bounds()
        if (right - left) * (top - bottom) < page.get_width() * page.get_height() / 100:
            continue  # a small logo
        filters = item.get_filters()
        if filters == ["FlateDecode"]:
            packed, unpack = io.BytesIO(bytes(item.get_data())[2:]), zlib.decompressobj(-zlib.MAX_WBITS)
            while not unpack.eof:
                more = unpack.unconsumed_tail or packed.read(1 << 16)
                if not more:
                    raise ValueError("cut off")
                unpack.decompress(more, 1 << 20)
        elif filters and filters[-1] in ("DCTDecode", "JPXDecode"):
            with Image.open(io.BytesIO(item.get_data(decode_simple=True))) as picture:
                picture.load()
        else:
            item.get_bitmap()


def _draw_pdf(path: str, number: int) -> tuple[Image, bool]:
    import pypdfium2
    with _PDFIUM:
        document = pypdfium2.PdfDocument(path)
        try:
            document.init_forms()  # draws filled-in form fields too
            page = document[number]
            try:
                _check_pictures(page)
            except Exception as exc:
                raise OcrError(f"There's a damaged picture on page {number + 1}.") from exc
            size = page.get_size()
            scale = min(_PDF_SCALE, _PDF_SIDE / _length_at_once(size))
            _too_wide(size, scale, 1)
            return page.render(scale=scale, grayscale=True).to_pil().copy(), number + 1 >= len(document)
        finally:
            document.close()


def _open_image(path: str, number: int) -> tuple[Image, bool]:
    from PIL import Image, ImageOps
    if path.lower().endswith((".heic", ".heif")):
        import pillow_heif
        pillow_heif.register_heif_opener()
    with Image.open(path) as image:
        # A TIFF can hold a whole document. The frames of a GIF are an animation.
        last = image.format != "TIFF" or number + 1 >= getattr(image, "n_frames", 1)
        if number:
            image.seek(number)
        upright = ImageOps.exif_transpose(image)
        if upright.mode.startswith(("I", "F")):  # more than 8 bits, which would all turn white
            exact = upright.convert("I").convert("F") if upright.mode != "F" else upright
            darkest, brightest = exact.getextrema()
            scale = 255 / (brightest - darkest) if brightest > darkest else 0
            upright = exact.point(lambda value: value * scale + (255 - brightest * scale))
        if upright.has_transparency_data:
            paper = Image.new("RGBA", upright.size, "white")
            paper.alpha_composite(upright.convert("RGBA"))
            upright = paper
        return upright.convert("L"), last


def draw_page(path: str, number: int = 0) -> tuple[Image, bool]:
    """Return a page as an upright gray picture that's good to read, and whether it's the last one."""
    from PIL import Image
    try:
        image, last = (_draw_pdf if path.lower().endswith(".pdf") else _open_image)(path, number)
    except OcrError:
        raise
    except ImportError as exc:
        raise OcrMissing(f"UniFile can't open this kind of file without the {exc.name} package.") from exc
    except OSError as exc:
        # Pillow has no other error for a picture that's damaged.
        reason = exc.strerror if isinstance(exc, PermissionError | FileNotFoundError) else "it's damaged"
        raise OcrError(f"The picture can't be opened: {reason}.") from exc
    except Image.DecompressionBombError as exc:
        raise OcrError("The picture is too large to open.") from exc
    except Exception as exc:  # PdfiumError, and whatever a damaged picture sets off in Pillow
        raise OcrError(f"The file can't be opened: {str(exc).strip().rstrip('.')}.") from exc
    longest = _length_at_once(image.size)
    side = min(max(longest, min(_SHORTEST, longest * _MOST_ENLARGED)), _LONGEST)
    _too_wide(image.size, side / longest, 0.5)
    if side != longest:
        size = [max(1, round(length * side / longest)) for length in image.size]
        image = image.resize(size, Image.Resampling.LANCZOS, reducing_gap=2.0)
    return image, last


# What was read before --------------------------------------------------------------
class PageCache:
    """The text of pages in a small database. It has no file names, and the oldest pages go first."""

    _SCHEMA = """CREATE TABLE IF NOT EXISTS pages (
        file TEXT NOT NULL, reader TEXT NOT NULL, page INTEGER NOT NULL, last INTEGER NOT NULL,
        text TEXT NOT NULL, used REAL NOT NULL, PRIMARY KEY (file, reader, page)) WITHOUT ROWID"""

    def __init__(self, path: str | None = None, *, most_pages: int = 50_000, most_chars: int = 25_000_000):
        self.path = path or os.path.join(_APP_DATA_DIR, "scanned-text.sqlite")
        self.most_pages, self.most_chars = most_pages, most_chars
        self._lock = threading.Lock()
        self._db: sqlite3.Connection | None = None
        self._added = 0

    def _run(self, statement: str, values: tuple = ()) -> list[tuple]:
        """Run one statement. A cache that doesn't work only makes things slower, so it never raises."""
        with self._lock:
            try:
                if self._db is None:
                    os.makedirs(os.path.dirname(self.path), exist_ok=True)
                    self._db = connect_sqlite(self.path, check_same_thread=False)
                    self._db.execute(self._SCHEMA)
                rows = self._db.execute(statement, values).fetchall()
                self._db.commit()
                return rows
            except (OSError, sqlite3.Error, RuntimeError) as exc:
                logger.warning("The text cache can't be used right now: %s", exc)
                return []

    def get(self, file: str, reader: str, page: int) -> tuple[str, bool] | None:
        key = (file, reader, page)
        rows = self._run("SELECT text, last, used FROM pages WHERE file=? AND reader=? AND page=?", key)
        if not rows:
            return None
        text, last, used = rows[0]
        if time.time() - used > 86_400:
            self._run("UPDATE pages SET used=? WHERE file=? AND reader=? AND page=?", (time.time(), *key))
        return text, bool(last)

    def put(self, file: str, reader: str, page: int, text: str, last: bool) -> None:
        self._run("INSERT OR REPLACE INTO pages VALUES (?, ?, ?, ?, ?, ?)", (file, reader, page, last, text, time.time()))
        self._added += 1
        if self._added % 200 == 1:
            self.trim()

    def trim(self) -> None:
        self._run("""DELETE FROM pages WHERE (file, reader, page) IN (
            SELECT file, reader, page FROM (
                SELECT file, reader, page, ROW_NUMBER() OVER newest AS pages, SUM(LENGTH(text)) OVER newest AS chars
                FROM pages WINDOW newest AS (ORDER BY used DESC, file, reader, page ROWS UNBOUNDED PRECEDING))
            WHERE pages > ? OR chars > ?)""", (self.most_pages, self.most_chars))

    def close(self) -> None:
        with self._lock:
            if self._db is not None:
                self._db.close()
                self._db = None


cache = PageCache()
_hashes: OrderedDict[str, tuple[tuple[int, int], str]] = OrderedDict()
_hashes_lock = threading.Lock()


def _stamp(path: str) -> tuple[int, int]:
    info = os.stat(path)
    return info.st_size, info.st_mtime_ns


def _content(path: str, *, only_known: bool) -> tuple[str, tuple[int, int]]:
    """Return the hash of a file. It's worked out again only when the size or the time changed."""
    name, stamp = os.path.normcase(os.path.abspath(path)), _stamp(path)
    with _hashes_lock:
        known = _hashes.get(name)
        if known and known[0] == stamp:
            _hashes.move_to_end(name)
            return known[1], stamp
    if only_known:
        raise NotRead("Its text hasn't been read.")
    with open(path, "rb") as handle:
        digest = hashlib.file_digest(handle, "sha256").hexdigest()
    with _hashes_lock:
        _hashes[name] = (stamp, digest)
        while len(_hashes) > 20_000:
            _hashes.popitem(last=False)
    return digest, stamp


# Text -------------------------------------------------------------------------------
def _scan_text(path: str, pages: int, engine: str, language: str, cancel: Callable[[], bool] | None,
               only_known: bool, own: dict[int, tuple[str, bool, bool]] | None = None) -> FileText:
    reader, language = choose(engine, language)
    name = f"{reader.key} {language} {_READING}"
    texts: list[str] = []
    last = fresh = False
    try:
        file, stamp = _content(path, only_known=only_known)
        for number in range(pages):
            if cancel and cancel():
                raise OcrStopped
            text, ends, scanned = own[number] if own else ("", False, True)
            known = cache.get(file, name, number) if scanned else (text, ends)
            if known is None:
                if only_known:
                    raise NotRead("Its text hasn't been read.")
                image, last = draw_page(path, number)
                if _stamp(path) != stamp:
                    raise OcrError("The file changed while it was being read.")
                known = lines_of(_read_page(reader, image, language))[:PAGE_CHARS], last
                cache.put(file, name, number, *known)
                fresh = True
            texts.append(known[0])
            if scanned:  # what's drawn is read, and what the page says itself has no mistakes
                texts.append(text)
            last = known[1]
            if last:
                break
    except OSError as exc:
        raise OcrError(f"The file can't be read: {exc.strerror or exc}.") from exc
    cut = any(len(text) >= PAGE_CHARS for text in texts)
    return FileText("\n\n".join(filter(None, texts)), scan=True, more=cut or not last, cut=cut, fresh=fresh)


def _read_page(reader: Engine, image: Image, language: str) -> list[Word]:
    """Read a page, a long one piece by piece. The pieces overlap, so no line is cut in two."""
    width, height = image.size
    if not _is_tall(width, height):
        return _read(reader, image, language)
    words: list[Word] = []
    shared, top = width // 4, 0
    while True:
        bottom = min(top + 2 * width, height)
        first, last = (top + shared / 2 if top else 0), (bottom - shared / 2 if bottom < height else height)
        above = [word for word in words if word.middle > first - shared]
        for word in _read(reader, image.crop((0, top, width, bottom)), language):
            word = word._replace(middle=word.middle + top)
            # A line right on the border can count for both pieces or for neither, so it's looked for.
            near = word.height / 2
            if first - near <= word.middle < last and not any(
                    abs(other.middle - word.middle) < near and other.left < word.left + word.width
                    and word.left < other.left + other.width for other in above):
                words.append(word)
        if bottom == height:
            return words
        top = bottom - shared


def _read(reader: Engine, image: Image, language: str) -> list[Word]:
    try:
        return reader.read(image, language)
    except OcrError:
        raise
    except Exception as exc:
        raise OcrError(f"{reader.label} couldn't read it: {exc}") from exc


def file_text(path: str, *, pages: int = PAGES, engine: str = "auto", language: str = "",
              cancel: Callable[[], bool] | None = None, only_known: bool = False, every_picture: bool = False) -> FileText:
    """Return the text in a file. A picture and the pages of a PDF without text of their own are read as scans.

    Raises OcrError when there's a scan that can't be read, because "no text" would be the
    wrong answer. ``cancel`` is asked before every page, and OcrStopped is raised when it says
    yes. ``only_known`` reads no scan: it returns what's in the cache or raises NotRead.
    ``every_picture`` reads the large pictures on pages with plenty of text of their own too.
    """
    from unifile.engine import extract_file_text, text_limit
    if is_placeholder_file(path):
        raise OcrError("It's only in the cloud, and opening it would download it.")
    ext, own = os.path.splitext(path)[1].lower(), None
    if ext not in IMAGE_EXTS:
        text = extract_file_text(path, pages)
        own = _own_pages(path, pages, every_picture) if text and ext == ".pdf" else None
        if own is None and (text or ext != ".pdf"):
            cut = len(text) >= text_limit(pages)
            return FileText(text, more=cut, cut=cut)
    return _scan_text(path, pages, engine, language, cancel, only_known, own)
