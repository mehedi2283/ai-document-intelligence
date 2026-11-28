import shutil

import pymupdf
import pytest
from PIL import Image, ImageDraw, ImageFont

from app.preview import find_boxes, render_png, sheet_table, variants


@pytest.fixture()
def digital_pdf(tmp_path):
    path = tmp_path / "inv.pdf"
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), "Invoice No: INV-1001\nSupplier: Acme Ltd\nTotal Due: USD 1,711.60")
    doc.save(path)
    return str(path)


def test_render_png(digital_pdf):
    png = render_png(digital_pdf, "pdf", 1)
    assert png.startswith(b"\x89PNG")
    with pytest.raises(ValueError):
        render_png(digital_pdf, "pdf", 2)


def test_variants_cover_number_formats():
    assert {"1711.60", "1,711.60", "1711.6"} <= set(variants("1711.6"))
    assert variants("INV-1001") == ["INV-1001"]
    assert variants("2024-02-05") == ["2024-02-05"]  # dates are not treated as numbers


def test_find_on_digital_pdf(digital_pdf):
    boxes = find_boxes(digital_pdf, "pdf", 1, "1711.60")  # printed as 1,711.60
    assert len(boxes) == 1
    x0, y0, x1, y1 = boxes[0]
    assert 0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1
    assert find_boxes(digital_pdf, "pdf", 1, "Acme Ltd")
    assert find_boxes(digital_pdf, "pdf", 1, "nothing like this") == []


@pytest.mark.skipif(shutil.which("tesseract") is None, reason="tesseract not installed")
def test_find_on_scanned_image(tmp_path):
    path = tmp_path / "scan.png"
    img = Image.new("RGB", (1400, 300), "white")
    ImageDraw.Draw(img).text((40, 100), "INVOICE INV-2024 TOTAL 150.00", fill="black", font=ImageFont.load_default(size=48))
    img.save(path)
    total = find_boxes(str(path), "png", 1, "150.00")
    number = find_boxes(str(path), "png", 1, "INV-2024")
    assert len(total) == 1 and len(number) == 1
    assert total[0][0] > number[0][2]  # the total is printed to the right of the invoice number


def test_sheet_table():
    t = sheet_table('Sheet: March\nInvoice No,Total\nA-1,"1,200.00"\nA-2,5\n')
    assert t == {"name": "March", "columns": ["Invoice No", "Total"], "rows": [["A-1", "1,200.00"], ["A-2", "5"]], "total_rows": 2}
    assert sheet_table("plain page text") is None
