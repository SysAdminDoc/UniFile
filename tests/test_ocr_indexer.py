"""The OCR Indexer: pages are drawn by pypdfium2, and what they say is stored in the tag library."""
import threading
import time

import pytest

from tests.folder_rules_kit import make_pdf
from tests.scan_kit import forget_everything
from unifile import ocr
from unifile.ocr_indexer import OcrDialog, OcrWorker
from unifile.tagging.library import TagLibrary

pytest.importorskip("pypdfium2")
Image = pytest.importorskip("PIL.Image")

# One 72x72 pt page holding a single form field that paints itself solid black.
FORM_PDF = b"""%PDF-1.7
1 0 obj <</Type/Catalog/Pages 2 0 R/AcroForm<</Fields[4 0 R]>>>> endobj
2 0 obj <</Type/Pages/Kids[3 0 R]/Count 1>> endobj
3 0 obj <</Type/Page/Parent 2 0 R/MediaBox[0 0 72 72]/Annots[4 0 R]>> endobj
4 0 obj <</Type/Annot/Subtype/Widget/FT/Tx/T(name)/F 4/P 3 0 R/Rect[0 0 72 72]/AP<</N 5 0 R>>>> endobj
5 0 obj <</Type/XObject/Subtype/Form/BBox[0 0 72 72]/Length 24>> stream
0 0 0 rg 0 0 72 72 re f
endstream endobj
trailer <</Root 1 0 R>>
%%EOF
"""


def test_pdf_page_is_drawn_at_300_dpi(tmp_path):
    pdf = tmp_path / "scan.pdf"
    page = Image.new("RGB", (800, 400), "white")
    page.paste((200, 0, 0), (0, 0, 400, 400))
    page.save(pdf, resolution=100, append_images=[Image.new("RGB", (50, 50))], save_all=True)

    image, last = ocr.draw_page(str(pdf))

    assert not last and image.size == (2400, 1200)
    assert image.getpixel((600, 600)) < 100 and image.getpixel((1800, 600)) > 240
    assert ocr.draw_page(str(pdf), 1)[1]
    pdf.unlink()  # fails on Windows if the page is still held open


def test_filled_form_fields_are_drawn(tmp_path):
    pdf = tmp_path / "form.pdf"
    pdf.write_bytes(FORM_PDF)

    image, last = ocr.draw_page(str(pdf))

    assert last and image.getpixel((image.width // 2, image.height // 2)) < 100


def test_broken_pdf_is_reported_as_not_drawn(tmp_path):
    pdf = tmp_path / "broken.pdf"
    pdf.write_bytes(b"not a pdf")

    with pytest.raises(ocr.OcrError, match="can't be opened"):
        ocr.draw_page(str(pdf))

    pdf.unlink()


# The library --------------------------------------------------------------------

@pytest.fixture
def library(tmp_path):
    library = TagLibrary(str(tmp_path / "library"))
    library.open()
    yield library
    library.close()


def fill(library, scans):
    """Three files with text, one picture without any, a damaged one and a note that's none of its business."""
    folder = scans.folder / "library"
    scans.make("photo.png", "Invoice 12", folder=folder)
    scans.make("scan.pdf", "Cover", "Invoice 13", folder=folder)
    scans.make("cat.png", "", folder=folder)
    (folder / "bill.pdf").write_bytes(make_pdf("Invoice 14"))
    (folder / "bad.png").write_bytes(b"\x89PNG\r\n\x1a\nnothing")
    (folder / "note.txt").write_text("Invoice 15", encoding="utf-8")
    return {path.name: library.add_entry(str(path)).id for path in sorted(folder.glob("*.*")) if path.is_file()}


def read(library, **options):
    results = []
    worker = OcrWorker(library, **options)
    worker.ended.connect(results.append)
    worker.run()
    return results[0]


def test_the_text_is_stored_beside_the_ai_summary(library, scans):
    entries = fill(library, scans)
    library.set_entry_field(entries["photo.png"], "ai_summary", "A photo of a bill")

    result = read(library)

    assert (result.stored, result.empty, result.in_cloud, result.ended) == (3, 1, 0, "")
    assert result.problems == ["bad.png: The picture can't be opened: it's damaged."]
    assert library.get_entry_fields(entries["photo.png"]) == {"ai_summary": "A photo of a bill", "file_text": "Invoice 12"}
    found = {entry.filename for entry in library.search_entries("field:file_text=invoice")}
    assert found == {"photo.png", "scan.pdf", "bill.pdf"}


def test_a_second_run_goes_on_and_notices_changes(library, scans):
    entries = fill(library, scans)
    first = read(library, most=2)
    assert (first.stored, first.empty, first.ended) == (1, 1, "enough")  # bill.pdf and cat.png
    forget_everything()
    second = read(library, most=2)
    assert (second.stored, second.ended) == (2, "")  # photo.png and scan.pdf
    assert (read(library, most=2).stored, len(scans.read_pages)) == (0, 4)

    scans.make("photo.png", "Letter", folder=scans.folder / "library")
    scans.make("scan.pdf", "", folder=scans.folder / "library")
    read(library)
    assert library.get_entry_fields(entries["photo.png"]) == {"file_text": "Letter"}
    assert library.get_entry_fields(entries["scan.pdf"]) == {}


@pytest.fixture
def dialog(library, qtbot):
    made = OcrDialog(library)
    qtbot.addWidget(made)
    yield made
    made.done(0)


def test_run_ocr_on_library(library, scans, dialog, qtbot):
    fill(library, scans)
    qtbot.waitUntil(dialog.btn_run.isEnabled, timeout=5000)
    names = [dialog.cmb_language.itemText(row) for row in range(dialog.cmb_language.count())]
    assert names == ["English, United States (en-US)", "German, Germany (de-DE)"]
    dialog.cmb_language.setCurrentIndex(1)
    changed = []
    dialog.library_changed.connect(lambda: changed.append(True))
    dialog.btn_run.click()
    assert not dialog.btn_run.isEnabled() and dialog.btn_stop.isEnabled()
    qtbot.waitUntil(dialog.btn_run.isEnabled, timeout=10000)
    assert dialog.lbl_status.text() == "New text from 3 files. 1 file has no text. 1 file couldn't be read:"
    assert dialog.txt_problems.toPlainText().startswith("bad.png:") and changed
    assert set(scans.languages_used) == {"de-DE"}
    for control in (dialog.cmb_engine, dialog.cmb_language, dialog.spn_most, dialog.txt_problems, dialog.btn_run, dialog.btn_stop):
        assert control.accessibleName() and control.accessibleDescription()


@pytest.mark.parametrize("how", ["stop", "close"])
def test_stop_and_close_end_the_reading(library, scans, dialog, qtbot, how):
    for number in range(20):
        path = scans.make(f"{number:02}.png", f"Page {number}", folder=scans.folder / "library")
        library.add_entry(str(path))
    scans.before_page = lambda: ocr.time.sleep(0.05)
    qtbot.waitUntil(dialog.btn_run.isEnabled, timeout=5000)
    dialog.btn_run.click()
    worker = dialog._worker
    qtbot.waitUntil(lambda: len(scans.read_pages) >= 2, timeout=10000)
    if how == "stop":
        dialog.btn_stop.click()
        qtbot.waitUntil(dialog.btn_run.isEnabled, timeout=10000)
        assert dialog.lbl_status.text().startswith("Stopped. New text from ")
    else:
        dialog.reject()
        qtbot.waitUntil(worker.isFinished, timeout=10000)
    count = len(scans.read_pages)
    assert count < 20 and len(library.search_entries("field:file_text=page")) == count


def test_closing_never_waits_for_a_slow_page(library, scans, dialog, qtbot):
    pages, go_on = [], threading.Event()

    def before_page():
        pages.append(1)
        if len(pages) == 2:
            go_on.wait(20)

    scans.before_page = before_page
    for name in ("a.png", "b.png"):
        library.add_entry(str(scans.make(name, f"Page {name}", folder=scans.folder / "library")))
    qtbot.waitUntil(dialog.btn_run.isEnabled, timeout=5000)
    dialog.btn_run.click()
    worker = dialog._worker
    qtbot.waitUntil(lambda: len(pages) == 2, timeout=10000)
    timer = threading.Timer(5, go_on.set)  # the old window waited for this
    timer.start()
    begin = time.monotonic()
    dialog.reject()
    took = time.monotonic() - begin
    timer.cancel()
    assert took < 2
    with qtbot.waitSignal(dialog.library_changed, timeout=10000):  # the first file's text was stored
        go_on.set()
    qtbot.waitUntil(worker.isFinished, timeout=10000)


def test_the_dialog_says_why_it_cannot_start(library, scans, qtbot):
    scans.trouble = "Windows can't read text in any of your languages yet."
    dialog = OcrDialog(library)
    qtbot.addWidget(dialog)
    qtbot.waitUntil(lambda: dialog.lbl_status.text() == scans.trouble, timeout=5000)
    assert not dialog.btn_run.isEnabled()
    dialog.done(0)

    scans.trouble = ""
    closed = OcrDialog(TagLibrary())
    qtbot.addWidget(closed)
    qtbot.waitUntil(lambda: closed.lbl_status.text() == "Open a tag library first.", timeout=5000)
    assert not closed.btn_run.isEnabled()
    closed.done(0)


def test_text_from_a_file_is_not_taken_for_html(library, scans, qtbot):
    from unifile.dialogs.tag_library import TagLibraryPanel

    path = scans.make("page.png", "<h1>Total</h1>\n5 < 6", folder=scans.folder / "library")
    library.add_entry(str(path))
    read(library)
    panel = TagLibraryPanel()
    qtbot.addWidget(panel)
    panel.open_library(str(scans.folder / "library"))
    panel.tbl_entries.selectRow(0)
    assert "File Text: <h1>Total</h1>\n5 < 6" in panel._preview_fields.toPlainText()
    panel.close_library()
