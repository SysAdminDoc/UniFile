"""PDF pages are drawn by pypdfium2 before OCR reads them."""
import pytest

from unifile.ocr_indexer import OcrWorker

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


def _render(pdf, tmp_path):
    out = tmp_path / "page.png"
    return OcrWorker._render_pdf_page(None, str(pdf), str(out)), out


def test_pdf_page_is_rendered_at_150_dpi(tmp_path):
    pdf = tmp_path / "scan.pdf"
    page = Image.new("RGB", (200, 100), "white")
    page.paste((200, 0, 0), (0, 0, 100, 100))
    page.save(pdf, resolution=100, append_images=[Image.new("RGB", (50, 50))], save_all=True)

    rendered, out = _render(pdf, tmp_path)

    assert rendered
    with Image.open(out) as image:
        assert image.size == (300, 150)
        left, right = (image.convert("RGB").getpixel((x, 75)) for x in (75, 225))
    assert left[0] > 150 and max(left[1:]) < 40
    assert min(right) > 240
    pdf.unlink()  # fails on Windows if the page is still held open


def test_filled_form_fields_are_drawn(tmp_path):
    pdf = tmp_path / "form.pdf"
    pdf.write_bytes(FORM_PDF)

    rendered, out = _render(pdf, tmp_path)

    assert rendered
    with Image.open(out) as image:
        assert max(image.convert("RGB").getpixel((75, 75))) < 100


def test_broken_pdf_is_reported_as_not_rendered(tmp_path):
    pdf = tmp_path / "broken.pdf"
    pdf.write_bytes(b"not a pdf")

    rendered, _out = _render(pdf, tmp_path)

    assert not rendered
    pdf.unlink()
