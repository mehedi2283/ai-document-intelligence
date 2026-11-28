import shutil

import pandas as pd
import pymupdf as fitz
import pytest
from PIL import Image, ImageDraw, ImageFont

from app.extractors import ExtractionError, PageText, detect_type, extract_pages, invoices_from_table, read_tables, split_invoices

has_tesseract = pytest.mark.skipif(shutil.which("tesseract") is None, reason="tesseract not installed")


def test_detect_type_by_magic_bytes():
    assert detect_type(b"%PDF-1.7", "x.bin") == "pdf"
    assert detect_type(b"\x89PNG\r\n\x1a\n...", "x.jpg") == "png"  # content wins over extension
    assert detect_type(b"\xff\xd8\xff\xe0", "x") == "jpg"
    assert detect_type(b"II*\x00", "x") == "tiff"
    assert detect_type(b"PK\x03\x04", "a.xlsx") == "xlsx"
    assert detect_type(b"a,b,c\n1,2,3", "a.csv") == "csv"
    with pytest.raises(ExtractionError):
        detect_type(b"MZ\x90\x00", "evil.pdf")  # an .exe renamed to .pdf
    with pytest.raises(ExtractionError):
        detect_type(b"PK\x03\x04", "a.zip")


def test_digital_pdf_multi_page(tmp_path):
    path = tmp_path / "two.pdf"
    doc = fitz.open()
    for n in (1, 2):
        doc.new_page().insert_text((72, 72), f"Invoice No: INV-100{n}\nSupplier: Acme Ltd\nTotal: {n}00.00")
    doc.save(path)
    pages = extract_pages(str(path), "pdf")
    assert len(pages) == 2 and not pages[0].ocr_used
    assert "INV-1001" in pages[0].text and "INV-1002" in pages[1].text
    assert len(split_invoices(pages)) == 2


def test_corrupted_pdf(tmp_path):
    path = tmp_path / "bad.pdf"
    path.write_bytes(b"%PDF-1.4\n garbage garbage")
    with pytest.raises(ExtractionError):
        extract_pages(str(path), "pdf")


def test_corrupted_image(tmp_path):
    path = tmp_path / "bad.png"
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 50)
    with pytest.raises(ExtractionError):
        extract_pages(str(path), "png")


def _text_image(text: str) -> Image.Image:
    img = Image.new("RGB", (1400, 300), "white")
    ImageDraw.Draw(img).text((40, 100), text, fill="black", font=ImageFont.load_default(size=48))
    return img


@has_tesseract
def test_ocr_image(tmp_path):
    path = tmp_path / "scan.png"
    _text_image("INVOICE INV-2024 TOTAL 150.00").save(path)
    pages = extract_pages(str(path), "png")
    assert pages[0].ocr_used and pages[0].ocr_confidence > 0.5
    assert "INV-2024" in pages[0].text.upper()


@has_tesseract
def test_scanned_pdf_uses_ocr(tmp_path):
    img_path, pdf_path = tmp_path / "s.png", tmp_path / "s.pdf"
    _text_image("INVOICE INV-7777 TOTAL 99.00").save(img_path)
    doc = fitz.open()
    doc.new_page().insert_image(fitz.Rect(0, 0, 595, 128), filename=str(img_path))
    doc.save(pdf_path)
    pages = extract_pages(str(pdf_path), "pdf")
    assert pages[0].ocr_used and "INV-7777" in pages[0].text.upper()


def test_csv_with_title_rows_and_grouping(tmp_path):
    path = tmp_path / "inv.csv"
    path.write_text(
        "Monthly export,,,,\n"
        "Invoice No,Supplier,Description,Amount,Total\n"
        "INV-1,Acme,Widget,40.00,100.00\n"
        ",,Gadget,60.00,\n"
        "INV-2,Beta Co,Service,\"1,200.00\",\"1,200.00\"\n"
    )
    tables = read_tables(str(path), "csv")
    invs = invoices_from_table(tables["csv"])
    assert [i["invoice_number"] for i in invs] == ["INV-1", "INV-2"]
    assert invs[0]["supplier_name"] == "Acme" and invs[0]["total"] == "100.00"
    assert [li["amount"] for li in invs[0]["line_items"]] == ["40.00", "60.00"]


def test_xlsx_multiple_sheets(tmp_path):
    path = tmp_path / "book.xlsx"
    with pd.ExcelWriter(path) as w:
        pd.DataFrame({"Invoice Number": ["A-1"], "Vendor": ["Acme"], "Total": [10]}).to_excel(w, sheet_name="Jan", index=False)
        pd.DataFrame({"Invoice Number": ["B-2"], "Vendor": ["Beta"], "Total": [20]}).to_excel(w, sheet_name="Feb", index=False)
        pd.DataFrame({"notes": ["nothing here"]}).to_excel(w, sheet_name="Notes", index=False)
    tables = read_tables(str(path), "xlsx")
    assert set(tables) == {"Jan", "Feb", "Notes"}
    assert invoices_from_table(tables["Feb"])[0]["invoice_number"] == "B-2"
    assert invoices_from_table(tables["Notes"]) is None  # goes to the LLM instead


def test_corrupted_xlsx(tmp_path):
    path = tmp_path / "bad.xlsx"
    path.write_bytes(b"PK\x03\x04 not really a zip")
    with pytest.raises(ExtractionError):
        read_tables(str(path), "xlsx")


def test_split_caps_group_size():
    pages = [PageText(i, "continued...") for i in range(1, 26)]
    assert [len(g) for g in split_invoices(pages)] == [10, 10, 5]


def test_invoice_number_must_be_on_the_same_line():
    from app.extractors import find_invoice_number

    # found by the evaluation: OCR puts "INVOICE" at the end of the letterhead line, above the address
    text = "Litware Print & Paper INVOICE\n221 Harbour Road, Suite 4 Invoice No: INV-2024-3001\n"
    assert find_invoice_number(text) == "INV-2024-3001"
    assert find_invoice_number("INVOICE\n221 Harbour Road") is None
