"""UniFile -- turning HEIC and WebP photos into JPGs. Only ever runs as an action of its own."""
from __future__ import annotations

import os
from collections.abc import Iterator

from unifile import fileops
from unifile.bootstrap import HAS_PILLOW_HEIF
from unifile.config import is_protected
from unifile.fileops import StepError
from unifile.journal import Journal
from unifile.walker import Skipped, Walk

EXTENSIONS = (".heic", ".heif", ".webp")
_QUALITY = 95


def find_photos(folder: str, deep: bool = True, skipped: Skipped | None = None) -> Iterator[str]:
    """Yield the photos in *folder* that can be converted."""
    for found in Walk(folder, depth=None if deep else 0, protected=is_protected, skipped=skipped):
        if found.name.lower().endswith(EXTENSIONS):
            yield found.path


def _has_transparency(image) -> bool:
    return "transparency" in image.info or (
        image.mode in ("RGBA", "LA", "PA") and image.getchannel("A").getextrema()[0] < 255)


def _write_jpg(photo: str, target: str) -> None:
    from PIL import Image
    with Image.open(photo) as image:
        if getattr(image, "n_frames", 1) > 1:
            raise StepError("It's animated or holds several pictures.")
        image.load()
        if _has_transparency(image):
            raise StepError("It has transparent parts.")
        kept = {name: image.info[name] for name in ("exif", "icc_profile", "xmp") if image.info.get(name)}
        if "exif" in kept and not kept["exif"].startswith(b"Exif\0\0"):
            kept["exif"] = b"Exif\0\0" + kept["exif"]  # a WebP leaves out the mark that a JPG needs
        flat = image if image.mode in ("RGB", "L") else image.convert("RGB")
        with open(target, "xb") as file:
            flat.save(file, "JPEG", quality=_QUALITY, **kept)
        with Image.open(target) as written:
            written.load()  # the original goes away next, so make sure this one opens
            if written.size != image.size:
                raise StepError("The JPG came out a different size, so it was thrown away.")


def convert_photo(journal: Journal, path: str) -> str:
    """Make a JPG next to *path* and send the original to the Recycle Bin. Returns the JPG's path."""
    from PIL import Image
    if is_protected(path):
        raise StepError("It's in a protected folder.")
    if not path.lower().endswith(".webp") and not HAS_PILLOW_HEIF:
        raise StepError("Reading it needs pillow-heif. Install it with: pip install pillow-heif")
    journal.tidy(os.path.dirname(os.path.abspath(path)))
    temp = fileops.temp_name(os.path.dirname(os.path.abspath(path)))
    try:
        before = os.stat(path)
        try:
            _write_jpg(path, temp)
        except Image.DecompressionBombError as exc:
            raise StepError("It's too big to convert (over 178 megapixels).") from exc
        except (OSError, ValueError, SyntaxError) as exc:  # how Pillow reports a damaged picture
            raise StepError(f"It couldn't be read: {exc}") from exc
        after = os.stat(path)
        if (after.st_size, after.st_mtime_ns) != (before.st_size, before.st_mtime_ns):
            raise StepError("It changed while it was being converted, so it was left alone.")
        fileops.copy_creation_date(path, temp)
        os.utime(temp, ns=(before.st_atime_ns, before.st_mtime_ns))  # sorting by date still works
        return journal.convert(path, temp, os.path.splitext(path)[0] + ".jpg")
    except OSError as exc:
        fileops._raise_readable(exc, path)
        raise AssertionError("unreachable") from exc
    finally:
        fileops._discard(temp)
