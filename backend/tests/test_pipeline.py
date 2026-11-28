from app.models import Correction, Document, Invoice, Page
from app.pipeline import ocr_confidence, poor_scan_issue


def make_invoice(ref, pages, corrections=()):
    doc = Document(pages=[Page(page_no=n, text="x", ocr_used=ocr, ocr_confidence=c) for n, ocr, c in pages])
    return Invoice(source_ref=ref, document=doc, corrections=list(corrections))


def test_ocr_confidence_uses_worst_page_of_the_invoice():
    inv = make_invoice("pages 2-3", [(1, True, 0.50), (2, True, 0.92), (3, True, 0.78)])
    assert ocr_confidence(inv) == 0.78  # page 1 belongs to another invoice


def test_poor_scan_flags_review():
    issue = poor_scan_issue(make_invoice("page 1", [(1, True, 0.77)]))
    assert issue["rule"] == "poor_scan" and "77%" in issue["message"]


def test_clean_scan_digital_page_and_spreadsheet_are_not_flagged():
    assert poor_scan_issue(make_invoice("page 1", [(1, True, 0.95)])) is None
    assert poor_scan_issue(make_invoice("page 1", [(1, False, None)])) is None
    assert poor_scan_issue(make_invoice("sheet Ledger", [(1, False, None)])) is None


def test_flag_cleared_after_human_correction():
    inv = make_invoice("page 1", [(1, True, 0.70)], corrections=[Correction(field="total", old_value="1", new_value="2")])
    assert poor_scan_issue(inv) is None
