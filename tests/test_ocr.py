"""Text in pictures and scanned PDFs: reading it, remembering it, and Folder Rules that need it."""
import os
import random
import types
import zipfile
import zlib
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from PyQt6.QtCore import QPoint, QPointF, Qt
from PyQt6.QtGui import QWheelEvent
from PyQt6.QtWidgets import QApplication

from tests.folder_rules_kit import make_pdf, move, rename, rule
from tests.scan_kit import add_picture, forget_everything
from unifile import ocr
from unifile.dialogs import folder_rules as window_module
from unifile.folder_rules import model
from unifile.folder_rules.facts import FileFacts
from unifile.folder_rules.planner import plan_folder
from unifile.folder_rules.receipts import read_receipt
from unifile.folder_rules.tokens import Uncertain

pytest.importorskip("pypdfium2")
Image, ImageDraw, ImageFont, ImageOps = (
    pytest.importorskip(f"PIL.{name}") for name in ("Image", "ImageDraw", "ImageFont", "ImageOps"))

INVOICE = [("content", "contains", "invoice")]


# Reading and remembering ------------------------------------------------------

def test_a_page_is_read_once_whatever_the_file_is_called(scans, tmp_path):
    path = scans.make("a.png", "Invoice 12")
    first = ocr.file_text(str(path))
    assert (first.text, first.scan, first.more, first.fresh) == ("Invoice 12", True, False, True)

    path = path.rename(tmp_path / "renamed.png")
    os.utime(path, (1_700_000_000, 1_700_000_000))
    forget_everything()  # a restart
    again = ocr.file_text(str(path))
    assert (again.text, again.fresh) == ("Invoice 12", False)
    assert scans.read_pages == ["Invoice 12"]

    scans.make("renamed.png", "Changed")
    assert ocr.file_text(str(path)).text == "Changed"
    assert ocr.file_text(str(path), language="de-DE").text == "Changed"  # another language can read it differently
    assert scans.languages_used == ["en-US", "en-US", "de-DE"]


def test_a_longer_reading_goes_on_where_the_shorter_one_stopped(scans):
    path = scans.make("scan.pdf", "One", "Two", "Three", "Four", "Five")
    short = ocr.file_text(str(path), pages=2)
    assert (short.text, short.more) == ("One\n\nTwo", True)
    long = ocr.file_text(str(path), pages=9)
    assert (long.text, long.more) == ("One\n\nTwo\n\nThree\n\nFour\n\nFive", False)
    assert scans.read_pages == ["One", "Two", "Three", "Four", "Five"]


def test_stopping_keeps_the_pages_that_were_read(scans):
    path = scans.make("scan.pdf", "One", "Two", "Three")
    with pytest.raises(ocr.OcrStopped):
        ocr.file_text(str(path), cancel=lambda: len(scans.read_pages) == 1)
    assert scans.read_pages == ["One"]
    assert ocr.file_text(str(path)).text == "One\n\nTwo\n\nThree"
    assert scans.read_pages == ["One", "Two", "Three"]


def test_files_with_text_of_their_own_are_not_scans(scans, tmp_path):
    (tmp_path / "bill.pdf").write_bytes(make_pdf("Invoice 12"))
    (tmp_path / "note.txt").write_text("Invoice 13", encoding="utf-8")
    (tmp_path / "tool.exe").write_bytes(b"MZ")
    found = [ocr.file_text(str(tmp_path / name)) for name in ("bill.pdf", "note.txt", "tool.exe")]
    assert [item.text for item in found] == ["Invoice 12", "Invoice 13", ""]
    assert not any(item.scan for item in found) and scans.read_pages == []


def test_the_scanned_pages_of_a_pdf_with_text_are_read_too(scans, tmp_path):
    scan = scans.make("page.png", "Total 33.75")
    path = tmp_path / "bill.pdf"
    path.write_bytes(make_pdf("Invoice 12, see the receipt", "", "Scanned with an app",
                              "A cover letter with plenty to say.\n" * 9))
    for page in (1, 2, 3):
        add_picture(path, Image.open(scan), page=page)
    first = ocr.file_text(str(path), pages=2)
    assert (first.text, first.scan, first.more) == ("Invoice 12, see the receipt\n\nTotal 33.75", True, True)
    whole = ocr.file_text(str(path), pages=4)
    assert whole.text.count("Total 33.75") == 2 and whole.text.endswith("plenty to say.") and not whole.more
    assert scans.read_pages == ["Total 33.75"] * 2

    path.write_bytes(make_pdf("Invoice 12"))
    assert ocr.file_text(str(add_picture(path, Image.open(scan), cover=0.3))).text == "Invoice 12"


def test_text_that_was_cut_off_is_never_called_complete(scans, tmp_path):
    (tmp_path / "long.txt").write_text("Total 5.00\n" + "filler\n" * 1500 + "Total 999.00\n", encoding="utf-8")
    short, long = (ocr.file_text(str(tmp_path / "long.txt"), pages=pages) for pages in (3, 10))
    assert short.more and "999.00" not in short.text and not long.more and "999.00" in long.text

    path = str(scans.make("long.png", "word " * 2000))
    for _again in range(2):  # off the picture, then out of the cache
        found = ocr.file_text(path, pages=10)
        assert found.more and len(found.text) == ocr.PAGE_CHARS


def test_what_cannot_be_read_is_not_called_empty(scans, tmp_path):
    (tmp_path / "bad.png").write_bytes(b"\x89PNG\r\n\x1a\nnothing")
    (tmp_path / "bad.pdf").write_bytes(b"%PDF-1.4 nothing")
    for name, reason in (("bad.png", "it's damaged"), ("bad.pdf", "can't be opened"), ("gone.jpg", "can't be read")):
        with pytest.raises(ocr.OcrError, match=reason):
            ocr.file_text(str(tmp_path / name))
    scans.before_page = lambda: 1 / 0
    with pytest.raises(ocr.OcrError, match="Windows couldn't read it"):
        ocr.file_text(str(scans.make("a.png", "Fine")))


def test_only_known_reads_nothing_new(scans):
    path = str(scans.make("a.png", "Invoice 12"))
    with pytest.raises(ocr.NotRead):
        ocr.file_text(path, only_known=True)
    assert scans.read_pages == []
    ocr.file_text(path)
    assert ocr.file_text(path, only_known=True).text == "Invoice 12"


def test_the_cache_keeps_the_newest_pages_and_no_file_names(tmp_path, monkeypatch):
    clock = iter(range(1000, 2000))
    monkeypatch.setattr(ocr.time, "time", lambda: next(clock))
    cache = ocr.PageCache(str(tmp_path / "pages.sqlite"), most_pages=3, most_chars=100)
    for number in range(5):
        cache.put(f"file{number}", "reader", 0, "x" * 10, True)
    cache.trim()
    assert [bool(cache.get(f"file{number}", "reader", 0)) for number in range(5)] == [False, False, True, True, True]
    cache.put("long", "reader", 0, "x" * 85, True)
    cache.trim()
    assert cache.get("long", "reader", 0) and cache.get("file4", "reader", 0) and not cache.get("file3", "reader", 0)
    cache.close()


def test_a_broken_cache_only_makes_it_slower(scans, tmp_path):
    (tmp_path / "app").mkdir()
    Path(ocr.cache.path).write_bytes(b"not a database" * 100)
    path = str(scans.make("a.png", "Invoice 12"))
    assert [ocr.file_text(path).text for _ in range(2)] == ["Invoice 12"] * 2


# Engines ----------------------------------------------------------------------

def test_the_reason_nothing_can_be_read_is_told(scans):
    path = str(scans.make("a.png", "Text"))
    with pytest.raises(ocr.OcrMissing, match='Windows can\'t read text in "fr-FR"'):
        ocr.file_text(path, language="fr-FR")
    scans.trouble = "Nothing is installed."
    ocr.choose.cache_clear()
    with pytest.raises(ocr.OcrMissing, match="Nothing is installed"):
        ocr.file_text(path)


def test_a_missing_tesseract_is_not_an_empty_page(monkeypatch):
    monkeypatch.setattr(ocr.shutil, "which", lambda _name: None)
    assert "isn't installed" in ocr.TesseractOcr().problem()


def test_tesseract_reads_a_page(monkeypatch):
    def program(command, **options):
        if "--list-langs" in command:
            return types.SimpleNamespace(returncode=0, stdout=b"List of available languages (3):\ndeu\neng\nosd\n", stderr=b"")
        assert command == ["tesseract", "stdin", "stdout", "-l", "deu", "tsv"] and options["input"].startswith(b"\x89PNG")
        head = "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext"
        rows = ["4\t1\t1\t1\t1\t0\t10\t10\t300\t20\t-1\t", '5\t1\t1\t1\t1\t1\t10\t10\t90\t20\t96\tSumme "A"',
                "5\t1\t1\t1\t1\t2\t300\t11\t60\t20\t95\t5,40"]
        return types.SimpleNamespace(returncode=0, stdout="\n".join([head, *rows]).encode(), stderr=b"")

    monkeypatch.setattr(ocr.shutil, "which", lambda _name: "tesseract")
    monkeypatch.setattr(ocr.subprocess, "run", program)
    engine = ocr.TesseractOcr()
    assert engine.problem() == "" and sorted(engine.languages()) == ["deu", "eng"]
    assert ocr.lines_of(engine.read(Image.new("L", (400, 50), 255), "deu")) == 'Summe "A"   5,40'
    monkeypatch.setattr(ocr.subprocess, "run", lambda *_a, **_k: types.SimpleNamespace(
        returncode=1, stdout=b"", stderr=b"Error opening data file"))
    with pytest.raises(ocr.OcrError, match="Error opening data file"):
        engine.read(Image.new("L", (400, 50), 255), "deu")


def test_rapidocr_never_gets_to_download_a_model(tmp_path, monkeypatch):
    (tmp_path / "models").mkdir()
    monkeypatch.setattr(ocr.importlib.util, "find_spec",
                        lambda _name: types.SimpleNamespace(origin=str(tmp_path / "__init__.py")))
    engine = ocr.RapidOcr()
    assert "isn't installed" in engine.problem()
    for name in engine._MODELS.values():
        (tmp_path / "models" / name).write_bytes(b"model")
    assert engine.problem() == ""


# Words to lines -------------------------------------------------------------------

def test_a_price_stands_beside_its_item():
    words = [ocr.Word(*row) for row in (
        ("SHOP", 100, 10, 80, 20), ("Wood", 10, 100, 50, 20), ("screws", 70, 101, 60, 20), ("Total", 10, 130, 50, 20),
        ("6.49", 300, 97, 40, 20), ("$6.49", 295, 133, 50, 20))]
    random.Random(1).shuffle(words)
    assert ocr.lines_of(words) == "SHOP\n\nWood screws   6.49\nTotal   $6.49"


def test_japanese_has_no_spaces_and_korean_does():
    row = [("合計", 10, 10, 40, 20), ("金額", 52, 10, 40, 20)]
    assert ocr.lines_of(ocr.Word(*word) for word in row) == "合計金額"
    row = [("합계", 10, 10, 40, 20), ("금액", 52, 10, 40, 20)]
    assert ocr.lines_of(ocr.Word(*word) for word in row) == "합계 금액"


def test_boxes_from_a_crooked_photo_are_leveled():
    # Two rows, five degrees down to the right. The price of the first is lower than the start of the second.
    slope = 0.0875
    boxes = [[(x, y + x * slope), (x + 60, y + (x + 60) * slope), (x + 60, y + 20 + (x + 60) * slope), (x, y + 20 + x * slope)]
             for x, y in ((0, 0), (400, 0), (0, 30), (400, 30))]
    assert ocr.lines_of(ocr._level(["Tea", "3.10", "Cake", "4.20"], boxes)) == "Tea   3.10\nCake   4.20"


# Pictures -------------------------------------------------------------------------

def test_pictures_are_upright_on_white_and_a_good_size(tmp_path):
    lying = Image.new("L", (400, 200), 200)
    lying.paste(0, (0, 0, 50, 200))  # dark on the left, which is the top once it stands
    exif = Image.Exif()
    exif[0x0112] = 6
    lying.save(tmp_path / "phone.jpg", exif=exif)
    image, last = ocr.draw_page(str(tmp_path / "phone.jpg"))
    assert last and image.mode == "L" and image.height == 2 * image.width
    assert image.height == 1600  # four times is as far as a small picture is enlarged
    assert image.getpixel((image.width // 2, 50)) < 40 and image.getpixel((image.width // 2, image.height - 50)) > 160

    Image.new("RGBA", (3000, 6000), (0, 0, 0, 0)).save(tmp_path / "clear.png")
    image, _last = ocr.draw_page(str(tmp_path / "clear.png"))
    assert image.size == (1600, 3200) and image.getpixel((5, 5)) == 255


class Stripes:
    """Reads a picture with a dark stripe for every line. The shade of a stripe says which line it is."""
    key, label = "stripes", "Stripes"

    def __init__(self):
        self.sizes = []

    def read(self, image, _language):
        self.sizes.append(image.size)
        words, start = [], None
        column = [*image.crop((image.width // 2, 0, image.width // 2 + 1, image.height)).tobytes(), 255]
        for row, shade in enumerate(column):
            if shade < 240 and start is None:
                start = row
            elif shade >= 240 and start is not None:
                middle = (start + row) / 2
                words.append(ocr.Word(f"{column[int(middle)]}", 10, middle, image.width - 20, row - start))
                start = None
        return words


@pytest.mark.parametrize("pitch", [30, 31, 37, 50])
def test_a_long_receipt_is_read_in_pieces_without_losing_a_line(tmp_path, pitch):
    count = 12_000 // pitch
    image = Image.new("L", (1000, count * pitch), "white")
    shades = [number % 200 for number in range(count)]
    for number, shade in enumerate(shades):
        image.paste(shade, (0, number * pitch + 5, 1000, number * pitch + 25))
    image.save(tmp_path / "long.png")
    drawn, last = ocr.draw_page(str(tmp_path / "long.png"))
    reader = Stripes()
    text = ocr.lines_of(ocr._read_page(reader, drawn, "en"))
    assert last and drawn.width == 1000 and all(height <= 2000 for _width, height in reader.sizes)
    assert [int(line) for line in text.splitlines() if line] == shades


def test_a_till_pdf_is_drawn_large_enough(tmp_path):
    Image.new("L", (300, 4000), "white").save(tmp_path / "till.pdf", resolution=100)
    assert ocr.draw_page(str(tmp_path / "till.pdf"))[0].width >= 900


def test_a_picture_that_would_be_too_small_to_read_is_not_called_empty(scans, tmp_path):
    Image.new("L", (9000, 700), "white").save(tmp_path / "wide.png")
    with pytest.raises(ocr.OcrError, match="too wide"):
        ocr.file_text(str(tmp_path / "wide.png"))


@pytest.mark.parametrize(("mode", "dark", "bright"), [("I;16", 3000, 60_000), ("I;16", 90, 4095), ("F", 0.1, 0.9)])
def test_pictures_with_more_than_8_bits_keep_their_letters(tmp_path, mode, dark, bright):
    image = Image.new(mode, (3000, 2000), bright)
    image.paste(Image.new(mode, (1500, 2000), dark), (0, 0))
    image.save(tmp_path / "deep.tif")
    drawn = ocr.draw_page(str(tmp_path / "deep.tif"))[0]
    assert drawn.getpixel((100, 100)) < 10 and drawn.getpixel((2900, 100)) > 245


def test_a_page_with_a_damaged_picture_is_not_called_read(scans, tmp_path):
    noise = Image.effect_noise((600, 800), 90)
    for cut in (1.0, 0.6):
        path = tmp_path / f"{cut}.pdf"
        path.write_bytes(make_pdf(""))
        add_picture(path, noise, cut=cut)
    ocr.draw_page(str(tmp_path / "1.0.pdf"))
    with pytest.raises(ocr.OcrError, match="damaged picture on page 1"):
        ocr.draw_page(str(tmp_path / "0.6.pdf"))

    Image.effect_noise((600, 800), 90).convert("RGB").quantize(16).save(tmp_path / "packed.png")
    document = zlib.compress(noise.tobytes())
    for part, damaged in ((len(document), False), (len(document) // 2, True)):
        path = tmp_path / "packed.pdf"
        path.write_bytes(_flate_pdf(document[:part]))
        if damaged:
            with pytest.raises(ocr.OcrError, match="damaged picture"):
                ocr.draw_page(str(path))
        else:
            ocr.draw_page(str(path))


def _flate_pdf(data):
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Count 1 /Kids [3 0 R] >>",
               b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Contents 4 0 R "
               b"/Resources << /XObject << /I 5 0 R >> >> >>",
               b"<< /Length 29 >>\nstream\nq 600 0 0 800 0 0 cm /I Do Q \nendstream",
               b"<< /Type /XObject /Subtype /Image /Width 600 /Height 800 /ColorSpace /DeviceGray /BitsPerComponent 8 "
               b"/Filter /FlateDecode /Length %d >>\nstream\n" % len(data) + data + b"\nendstream"]
    out, places = b"%PDF-1.4\n", []
    for number, body in enumerate(objects, 1):
        places.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    return out + b"xref\n0 6\n0000000000 65535 f \n" + b"".join(b"%010d 00000 n \n" % place for place in places) + (
        b"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % len(out))


def test_every_page_of_a_tiff_and_one_frame_of_a_gif(scans):
    assert ocr.file_text(str(scans.make("fax.tiff", "One", "Two"))).text == "One\n\nTwo"
    assert ocr.file_text(str(scans.make("cat.gif", "Tail", "Paw"))).text == "Tail"


def test_heic_photos_are_read(scans):
    pillow_heif = pytest.importorskip("pillow_heif")
    path = scans.make("photo.png", "Invoice 12")
    heic = path.with_suffix(".heic")
    pillow_heif.from_pillow(Image.open(path).convert("RGB")).save(heic, quality=90)
    assert ocr.file_text(str(heic)).text == "Invoice 12"


# Folder Rules -----------------------------------------------------------------------

def test_rules_find_words_in_photos_and_scanned_pdfs(scans, box):
    scans.make("photo.jpg", "Invoice 12", folder=box.inbox)
    scans.make("scan.pdf", "Cover", "Invoice 13", folder=box.inbox)
    scans.make("cat.jpg", "", folder=box.inbox)
    box.run(rule(INVOICE, move("Bills")))
    assert box.tree() == ["Bills/photo.jpg", "Bills/scan.pdf", "cat.jpg"]


def test_a_receipt_photo_gives_its_date_amount_and_vendor(scans, box):
    text = "CORNER HARDWARE\n88 Mill Street\nDate: 03/14/2026\nWood screws 31.47\nTax 2.28\nTOTAL 33.75"
    scans.make("IMG_1.jpg", text, folder=box.inbox)
    scans.make("IMG_2.jpg", text.replace("03/14", "03/04"), folder=box.inbox)  # March or April?
    plan, _result = box.run(rule([("kind", "is", "image")], rename("{doc_date:yyyy-MM-dd} {vendor} {amount}")))
    assert box.tree() == ["2026-03-14 CORNER HARDWARE 33.75.jpg", "IMG_2.jpg"]
    assert "could be" in next(item.message for item in plan.files if item.path.endswith("IMG_2.jpg"))


def test_rules_read_a_large_picture_on_a_page_with_text(scans, box):
    receipt = Image.open(scans.make("receipt.png", "TOTAL 33.75"))
    for name, text, cover in (("report.pdf", "Expense report for May", 0.45), ("stamped.pdf", "CONFIDENTIAL\n" * 20, 0.7),
                              ("logo.pdf", "Expense report for May", 0.25)):
        (box.inbox / name).write_bytes(make_pdf(text))
        add_picture(box.inbox / name, receipt, cover=cover, above=0.3)
    box.run(rule([("content", "contains", "expense report"), ("content", "contains", "33.75")], move("Reports")),
            rule([("content", "not_contains", "33.75")], move("No total")))
    assert box.tree() == ["No total/logo.pdf", "Reports/report.pdf", "stamped.pdf"]


def test_a_scan_with_the_text_a_scanner_added_is_not_read_again(scans, box):
    path = box.inbox / "scan.pdf"
    path.write_bytes(make_pdf("Invoice 12 from the oak tool shop\n" * 9).replace(b"50 750 Td", b"3 Tr 9 750 Td"))
    add_picture(path, Image.open(scans.make("page.png", "lnvoice 1Z")))
    box.run(rule([("content", "contains", "invoice 12")], move("Bills")))
    assert box.tree() == ["Bills/scan.pdf"] and scans.read_pages == []


@pytest.mark.parametrize("extra", [
    {"conditions": [("name", "contains", "bill")]},
    {"conditions": [("content", "contains", "invoice"), ("name", "contains", "bill")]},
    {"conditions": [("name", "contains", "photo"), ("content", "contains", "invoice")], "match": "any"},
    {"conditions": INVOICE, "except": [("extension", "is", "png")]},
])
def test_scans_are_only_read_when_the_rest_of_the_rule_leaves_it_open(scans, box, extra):
    scans.make("photo.png", "Invoice 12", folder=box.inbox)
    made = rule(extra["conditions"], move("Bills"), match=extra.get("match", "all"))
    made["except"] = [dict(zip(("field", "op", "value"), row, strict=True)) for row in extra.get("except", [])]
    box.run(made)
    assert scans.read_pages == []
    assert box.tree() == (["Bills/photo.png"] if made["match"] == "any" else ["photo.png"])


def test_word_files_that_cannot_be_read_are_not_called_empty(box, monkeypatch):
    path = box.file("letter.docx", "PK damaged")
    assert "It may be damaged" in problem_of(path)
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("word/document.xml", "<w:p>Invoice 12</w:p>" + "x" * 5_000_000)
    found = FileFacts(str(path), str(box.inbox)).file_text
    assert found.more and found.text.startswith("Invoice 12")
    monkeypatch.setattr("unifile.folder_rules.facts.is_placeholder_file", lambda _path: True)
    assert "only in the cloud" in problem_of(path)


def problem_of(path):
    with pytest.raises(Uncertain) as caught:
        _ = FileFacts(str(path), str(path.parent)).text
    return str(caught.value)


@pytest.mark.parametrize("op", ["contains", "not_contains"])
def test_a_scan_nobody_can_read_stays_where_it_is(scans, box, op):
    scans.make("photo.png", "Invoice 12", folder=box.inbox)
    box.file("note.txt", "Invoice" if op == "contains" else "Letter")
    scans.trouble = "Windows can't read text in any of your languages yet."
    plan, _result = box.run(rule([("content", op, "invoice")], move("Out")))
    assert box.tree() == ["Out/note.txt", "photo.png"]
    left = next(item for item in plan.files if item.path.endswith("photo.png"))
    assert left.status == "blocked" and scans.trouble in left.message


def test_each_rule_has_its_own_page_limit(scans, box):
    for name in ("scan.pdf", "text.pdf"):
        pages = ("One", "Two", "Three", "Four", f"Appendix {name}")
        scans.make(name, *pages, folder=box.inbox) if name == "scan.pdf" else \
            (box.inbox / name).write_bytes(make_pdf(*pages))
    appendix = [("content", "contains", "appendix")]
    box.run(rule(appendix, move("Out")))
    assert box.tree() == ["scan.pdf", "text.pdf"] and scans.read_pages == ["One", "Two", "Three"]
    box.run(rule(appendix, move("Short")), rule(appendix, move("Out"), pages=5))
    assert box.tree() == ["Out/scan.pdf", "Out/text.pdf"]


def test_the_page_limit_is_saved_shared_and_repaired(box, tmp_path):
    ruleset = box.rules(rule(INVOICE, move("Out"), pages=12), rule(INVOICE, move("Out"), pages=0), rule(INVOICE, move("Out")))
    assert [item["pages"] for item in ruleset["rules"]] == [12, 3, 3]
    assert model.export_sets(str(tmp_path / "share.json"), [ruleset], [])
    assert [item["pages"] for item in model.import_sets(str(tmp_path / "share.json"))[0][0]["rules"]] == [12, 3, 3]
    # A new limit makes a rule look at its files again. The usual one has to leave old rules as they are.
    twelve, _repaired, three = map(model.rule_fingerprint, ruleset["rules"])
    old = {key: value for key, value in ruleset["rules"][2].items() if key != "pages"}
    assert twelve != three == model.rule_fingerprint(old)


def test_a_total_on_a_scan_is_only_certain_when_all_of_it_was_read(scans, box):
    path = scans.make("scan.pdf", "OAK TOOLS\nTotal $5.00", "Two", "Three", "Four", folder=box.inbox)
    three, four = (FileFacts(str(path), str(box.inbox), pages=pages) for pages in (3, 4))
    with pytest.raises(Uncertain, match="too long to read to the end"):
        _ = three.amount
    assert four.amount == Decimal("5.00")


def test_planning_stops_between_two_pages(scans, box):
    for number in range(4):
        scans.make(f"{number}.pdf", f"First {number}", f"Second {number}", folder=box.inbox)
    ruleset = box.rules(rule(INVOICE, move("Out")))
    plan = plan_folder(ruleset, [], cancel=lambda: len(scans.read_pages) >= 3)
    assert scans.read_pages == ["First 0", "Second 0", "First 1"]
    assert [Path(item.path).name for item in plan.files] == ["0.pdf"]


# The window ---------------------------------------------------------------------------

@pytest.fixture
def window(qtbot, box):
    made = []

    def make():
        dialog = window_module.FolderRulesDialog(box.service)
        qtbot.addWidget(dialog)
        made.append(dialog)
        return dialog

    yield make
    for dialog in made:
        dialog.wait()


def pick(dialog, name):
    rows = [dialog.lst_test.item(row) for row in range(dialog.lst_test.count())]
    dialog.lst_test.setCurrentItem(next(row for row in rows if name in row.text()))
    return dialog.lbl_read.text(), dialog.txt_read.toPlainText()


def test_the_tester_shows_what_was_read_and_where_it_came_from(scans, box, window, qtbot):
    scans.make("photo.png", "Invoice 12\nTotal 5.00", folder=box.inbox)
    scans.make("cat.png", "", folder=box.inbox)
    box.file("note.txt", "Just a note")
    (box.inbox / "bad.png").write_bytes(b"\x89PNG\r\n\x1a\nnothing")
    scans.make("other.gif", "Not looked at", folder=box.inbox)
    box.rules(rule([*INVOICE, ("extension", "is_not", "gif")], move("Bills")))
    dialog = window()
    qtbot.waitUntil(lambda: dialog.lst_test.count() == 5, timeout=10000)
    assert dialog.lbl_test.text() == "Matches 1 of 5 files in the folder"
    assert pick(dialog, "photo.png") == ("Read from a scan: photo.png", "Invoice 12\nTotal 5.00")
    assert pick(dialog, "note.txt") == ("Text stored in note.txt", "Just a note")
    assert pick(dialog, "cat.png") == ("No text found in cat.png", "")
    assert "it's damaged" in pick(dialog, "bad.png")[0]
    assert "wasn't read" in pick(dialog, "other.gif")[0]
    assert "Not looked at" not in scans.read_pages
    assert dialog.txt_read.isReadOnly()
    assert dialog.txt_read.textInteractionFlags() & Qt.TextInteractionFlag.TextSelectableByMouse
    assert dialog.txt_read.accessibleName() and dialog.txt_read.accessibleDescription()


def test_changing_the_rule_or_closing_stops_the_reading(scans, box, window, qtbot):
    pages = [f"Page {number}" for number in range(20)]
    scans.make("long.pdf", *pages, folder=box.inbox)
    box.rules(rule(INVOICE, move("Bills"), pages=20))
    scans.before_page = lambda: ocr.time.sleep(0.05)
    dialog = window()
    qtbot.waitUntil(lambda: len(scans.read_pages) >= 2, timeout=10000)
    first = next(task for task in dialog._tasks if task.name == "test")
    dialog.editor.rows["conditions"][0].value.setText("bill")
    assert first.isInterruptionRequested()
    qtbot.waitUntil(lambda: len(scans.read_pages) >= 6, timeout=10000)  # the changed rule reads on
    dialog.close()
    dialog.wait()
    count = len(scans.read_pages)
    assert count < 20 and scans.read_pages == pages[:count]
    qtbot.wait(300)
    assert len(scans.read_pages) == count


def test_the_page_limit_is_offered_to_rules_that_read_text(scans, box, window, qtbot):
    box.rules(rule([("name", "contains", "x")], move("Out")), rule(INVOICE, move("Out")),
              rule([("name", "contains", "x")], move("{vendor}")))
    dialog = window()
    shown = []
    for row in range(3):
        dialog.lst_rules.setCurrentRow(row)
        shown.append(not dialog.editor.box_pages.isHidden())
    assert shown == [False, True, True]
    dialog.lst_rules.setCurrentRow(1)
    limit = dialog.editor.pages
    assert limit.value() == 3 and limit.accessibleName() and limit.accessibleDescription()
    limit.setValue(10)
    assert dialog.current_rule["pages"] == 10 and dialog.save()
    assert [item["pages"] for item in box.service.document()["sets"][0]["rules"]] == [3, 10, 3]
    limit.clearFocus()
    QApplication.sendEvent(limit, QWheelEvent(
        QPointF(5, 5), QPointF(5, 5), QPoint(0, 0), QPoint(0, -120), Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False))
    assert limit.value() == 10


# The real thing ---------------------------------------------------------------------------

def _windows_reads_english():
    engine = ocr.ENGINES.get("windows")
    if engine is None:
        return False
    return not engine.problem() and any(tag.startswith("en") for tag in engine.languages())


@pytest.fixture
def windows_ocr(tmp_path, monkeypatch):
    if not _windows_reads_english():
        pytest.skip("Windows text recognition for English isn't installed here")
    monkeypatch.setattr(ocr, "cache", ocr.PageCache(str(tmp_path / "app" / "scanned-text.sqlite")))
    yield
    ocr.cache.close()


def draw_receipt():
    lines = [("CORNER HARDWARE", ""), ("88 Mill Street", ""), ("Dayton, OH 45402", ""), ("", ""), ("Date: 03/14/2026", ""),
             ("", ""), ("Wood screws", "6.49"), ("Paint brush", "11.98"), ("Sandpaper", "13.00"), ("", ""),
             ("Subtotal", "31.47"), ("Sales tax", "2.28"), ("TOTAL", "$33.75")]
    image = Image.new("L", (620, 700), 255)
    pen, font = ImageDraw.Draw(image), ImageFont.load_default(28)
    for row, (item, price) in enumerate(lines):
        pen.text((40, 30 + row * 48), item, 0, font)
        pen.text((580, 30 + row * 48), price, 0, font, anchor="ra")
    return image


def save_receipt(path):
    image = draw_receipt()
    if path.stem == "lying":
        exif = Image.Exif()
        exif[0x0112] = 6  # turn it clockwise to look at it
        image.transpose(Image.Transpose.ROTATE_90).save(path, exif=exif, quality=92)
        assert ImageOps.exif_transpose(Image.open(path)).size == image.size
    else:
        image.save(path, **({"resolution": 150} if path.suffix == ".pdf" else {}))
    return path


@pytest.mark.parametrize("name", ["receipt.png", "receipt.pdf", "lying.jpg"])
def test_windows_reads_a_receipt(windows_ocr, tmp_path, name):
    found = ocr.file_text(str(save_receipt(tmp_path / name)))
    assert found.scan and not found.more
    receipt = read_receipt(found.text)
    assert (receipt.date.value, receipt.amount.value) == (date(2026, 3, 14), Decimal("33.75"))
    assert receipt.vendor.value == "CORNER HARDWARE"


def test_a_rule_files_real_scans(windows_ocr, box):
    for name in ("receipt.png", "receipt.pdf", "lying.jpg"):
        save_receipt(box.inbox / name)
    Image.new("L", (600, 400), 230).save(box.inbox / "empty.png")
    box.run(rule([("content", "contains", "sales tax")], move("{doc_date:yyyy}/{vendor}")))
    assert box.tree() == ["2026/CORNER HARDWARE/lying.jpg", "2026/CORNER HARDWARE/receipt.pdf",
                          "2026/CORNER HARDWARE/receipt.png", "empty.png"]


def test_the_tester_shows_what_windows_read(windows_ocr, box, window, qtbot):
    save_receipt(box.inbox / "receipt.png")
    box.rules(rule([("content", "contains", "sales tax")], move("Out")))
    dialog = window()
    qtbot.waitUntil(lambda: dialog.lbl_test.text() == "Matches 1 of 1 files in the folder", timeout=20000)
    source, text = pick(dialog, "receipt.png")
    assert source == "Read from a scan: receipt.png" and "Sales tax   2.28" in text
