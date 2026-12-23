"""Scans for tests, and a pretend text recognition that knows what they say."""
from pathlib import Path

from unifile import ocr


class Scans:
    """Stands in for Windows OCR. Every page it knows is one shade of gray, and ``read_pages`` lists what it read."""
    key, label = "windows", "Windows"

    def __init__(self, folder: Path):
        self.folder = folder
        self.trouble = ""
        self.known = ["en-US", "de-DE"]
        self.pages, self.read_pages, self.languages_used = [], [], []
        self.before_page = lambda: None

    def problem(self):
        return self.trouble

    def languages(self):
        return self.known

    def read(self, image, language):
        self.before_page()
        text = self.pages[round(image.getpixel((image.width // 2, image.height // 2)) / 10)]
        self.read_pages.append(text)
        self.languages_used.append(language)
        return [ocr.Word(word, 100 * column, 50 * row, 90, 20)
                for row, line in enumerate(text.splitlines()) for column, word in enumerate(line.split())]

    def make(self, name, *texts, folder=None):
        """Write a picture, or a PDF or TIFF with a page for each text. None of them has any text of its own."""
        path = (folder or self.folder) / name
        from PIL import Image

        path.parent.mkdir(parents=True, exist_ok=True)
        drawn = []
        for text in texts:
            if text not in self.pages:
                self.pages.append(text)
            drawn.append(Image.new("L", (60, 80), 10 * self.pages.index(text)))
        more = {"save_all": True, "append_images": drawn[1:]} if len(drawn) > 1 else {}
        drawn[0].save(path, **more)
        return path


def add_picture(path, picture, *, page=0, cover=1.0, cut=1.0, above=0.0):
    """Lay a picture over the lower part of a page of a PDF. With *cut* only that much of its data is there."""
    import io

    import pypdfium2
    data = io.BytesIO()
    picture.save(data, "JPEG", quality=95)
    document = pypdfium2.PdfDocument(path.read_bytes())
    sheet = document[page]
    image = pypdfium2.PdfImage.new(document)
    image.load_jpeg(io.BytesIO(data.getvalue()[:int(len(data.getvalue()) * cut)]), inline=True, autoclose=True)
    image.set_matrix(pypdfium2.PdfMatrix().scale(sheet.get_width(), sheet.get_height() * cover)
                     .translate(0, sheet.get_height() * above))
    sheet.insert_obj(image)
    sheet.gen_content()
    document.save(str(path))
    document.close()
    return path


def install(folder, monkeypatch):
    """Let the app read scans with the pretend one, and keep its cache inside the test."""
    scans = Scans(folder)
    monkeypatch.setattr(ocr, "ENGINES", {"windows": scans})
    monkeypatch.setattr(ocr, "cache", ocr.PageCache(str(folder / "app" / "scanned-text.sqlite")))
    ocr._hashes.clear()
    ocr.choose.cache_clear()
    return scans


def forget_everything(*, cache=False):
    """Start over like after a restart. With *cache* what was read before is gone too."""
    ocr._hashes.clear()
    ocr.choose.cache_clear()
    ocr.cache.close()
    if cache:
        Path(ocr.cache.path).unlink()
