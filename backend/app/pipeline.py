"""Document processing pipeline: extract text -> split into invoices -> AI extraction -> validation -> embeddings."""
import re
import time
from contextlib import contextmanager

from sqlalchemy import func, select

from .db import SessionLocal
from .extractors import SHEET_TYPES, ExtractionError, PageText, extract_pages, invoices_from_table, read_tables, sheet_text, split_invoices
from .llm import extract_invoice
from .models import INV_FIELDS, Document, Invoice, LineItem, Page, ProcessingEvent, ValidationIssue
from .search import embed
from .validation import LOW_CONFIDENCE, needs_review, parse_date, to_decimal, validate

MAX_SHEET_TEXT = 100_000  # a sheet without invoice columns larger than this is not sent to the LLM
POOR_OCR = 0.92  # measured on the eval set: clean scans read at 94-96% OCR confidence, degraded ones at 79-90%


def _s(v, n=255):
    return None if v in (None, "") else str(v).strip()[:n] or None


def to_columns(d: dict) -> dict:
    """Raw extracted values -> typed DB columns. Values that don't parse become None (validation reports them)."""
    cur = _s(d.get("currency"), 10)
    cur = cur.upper() if cur and len(cur) == 3 and cur.isalpha() else None
    return {
        "invoice_number": _s(d.get("invoice_number"), 100),
        "invoice_date": parse_date(d.get("invoice_date")),
        "supplier_name": _s(d.get("supplier_name")),
        "customer_name": _s(d.get("customer_name")),
        "subtotal": to_decimal(d.get("subtotal")),
        "tax": to_decimal(d.get("tax")),
        "total": to_decimal(d.get("total")),
        "currency": cur,
    }


def duplicate_issue(s, inv: Invoice) -> dict | None:
    """Same invoice number (and supplier, when known) in another record of the same source kind.
    A PDF and a spreadsheet holding the same invoice is a cross-verification pair, not a duplicate."""
    if not inv.invoice_number:
        return None
    sheet = inv.document.file_type in SHEET_TYPES
    q = (select(Invoice.document_id).join(Document)
         .where(func.lower(Invoice.invoice_number) == inv.invoice_number.lower(), Invoice.id != inv.id,
                Document.file_type.in_(SHEET_TYPES) if sheet else Document.file_type.notin_(SHEET_TYPES)))
    if inv.supplier_name:
        q = q.where(func.lower(Invoice.supplier_name) == inv.supplier_name.lower())
    other = s.execute(q.limit(1)).first()
    if not other:
        return None
    return {"rule": "duplicate_invoice", "severity": "error", "field": "invoice_number",
            "message": f"Invoice {inv.invoice_number} was already uploaded (document {other.document_id})."}


def ocr_confidence(inv: Invoice) -> float | None:
    """Lowest OCR confidence among the scanned pages this invoice came from (None if no page was OCR'd)."""
    m = re.match(r"pages? (\d+)(?:-(\d+))?$", inv.source_ref or "")
    if not m:
        return None
    lo, hi = int(m.group(1)), int(m.group(2) or m.group(1))
    confs = [p.ocr_confidence for p in inv.document.pages
             if lo <= p.page_no <= hi and p.ocr_used and p.ocr_confidence is not None]
    return min(confs) if confs else None


def poor_scan_issue(inv: Invoice) -> dict | None:
    """OCR misreads letters without the LLM noticing ("Coffee" -> "Cottee"), so poor scans always get a human check.
    Once a person has corrected the invoice, the flag is dropped."""
    conf = ocr_confidence(inv)
    if conf is None or conf >= POOR_OCR or inv.corrections:
        return None
    return {"rule": "poor_scan", "severity": "warning", "field": None,
            "message": f"The scan is hard to read (text recognised with {conf:.0%} confidence). Check every field against the page."}


def revalidate(s, inv: Invoice, data: dict) -> None:
    inv.issues = []
    s.flush()
    found = validate(data)
    found += [i for i in (duplicate_issue(s, inv), poor_scan_issue(inv)) if i]
    inv.issues = [ValidationIssue(**f) for f in found]
    inv.needs_review = needs_review(found)


def invoice_data(inv: Invoice) -> dict:
    """Current DB state in the shape validate() expects (used after manual corrections)."""
    d = {f: getattr(inv, f) for f in INV_FIELDS}
    d["line_items"] = [{"quantity": li.quantity, "unit_price": li.unit_price, "amount": li.amount} for li in inv.line_items]
    d["uncertain_fields"] = [f for f, c in (inv.field_confidence or {}).items() if c < LOW_CONFIDENCE]
    return d


def _save_invoice(s, doc: Document, data: dict, method: str, text: str, ref: str) -> Invoice:
    cols = to_columns(data)
    uncertain = set(data.get("uncertain_fields") or [])
    base = 1.0 if method == "spreadsheet" else 0.9
    conf = {f: (0.5 if f in uncertain else base) for f in INV_FIELDS if cols[f] is not None}
    inv = Invoice(document=doc, source_ref=ref, extraction_method=method, field_confidence=conf,
                  raw_json=data, source_text=text[:200_000], **cols)
    inv.line_items = [
        LineItem(position=n, description=_s(li.get("description"), 2000), quantity=to_decimal(li.get("quantity")),
                 unit_price=to_decimal(li.get("unit_price")), amount=to_decimal(li.get("amount")))
        for n, li in enumerate(data.get("line_items") or [])
    ]
    s.add(inv)
    s.flush()
    revalidate(s, inv, data)
    return inv


@contextmanager
def _stage(s, doc: Document, stage: str, ref: str | None = None):
    t = time.perf_counter()
    try:
        yield
    except Exception as e:
        if not hasattr(e, "stage"):
            e.stage = stage
        raise
    s.add(ProcessingEvent(document_id=doc.id, stage=stage, status="ok", message=ref,
                          duration_ms=int((time.perf_counter() - t) * 1000)))


def _progress(s, doc: Document, pct: int) -> None:
    if pct != doc.progress:
        doc.progress = pct
        s.commit()


def run(doc_id: int) -> None:
    with SessionLocal() as s:
        doc = s.get(Document, doc_id)
        if doc is None:
            return
        doc.invoices.clear()  # idempotent: reprocessing starts from scratch
        doc.pages.clear()
        doc.status, doc.error, doc.progress, doc.processing_ms = "processing", None, 0, None
        s.commit()
        t0 = time.perf_counter()

        candidates: list[tuple[dict | None, str, str]] = []  # (pre-mapped data or None, text, source ref)
        with _stage(s, doc, "extract_text"):
            if doc.file_type in SHEET_TYPES:
                pages = []
                for n, (name, df) in enumerate(read_tables(doc.storage_path, doc.file_type).items(), 1):
                    text = sheet_text(name, df)
                    pages.append(PageText(n, text))
                    mapped = invoices_from_table(df)
                    if mapped:
                        candidates += [(m, text, f"sheet {name}") for m in mapped]
                    elif len(text) <= MAX_SHEET_TEXT:
                        candidates.append((None, text, f"sheet {name}"))
                    else:
                        raise ExtractionError(f"sheet {name!r} has no invoice-number column and is too large for AI extraction")
            else:
                pages = extract_pages(doc.storage_path, doc.file_type, on_page=lambda i, n: _progress(s, doc, int(60 * i / n)))
                for g in split_invoices(pages):
                    ref = f"page {g[0].page_no}" if len(g) == 1 else f"pages {g[0].page_no}-{g[-1].page_no}"
                    candidates.append((None, "\n\n".join(p.text for p in g), ref))
            doc.pages = [Page(page_no=p.page_no, text=p.text, ocr_used=p.ocr_used, ocr_confidence=p.ocr_confidence) for p in pages]
            doc.page_count = len(pages)

        for k, (data, text, ref) in enumerate(candidates, 1):
            method = "spreadsheet"
            with _stage(s, doc, "ai_extract", ref):
                if data is None:
                    data, method = extract_invoice(text)
            with _stage(s, doc, "validate", ref):
                _save_invoice(s, doc, data, method, text, ref)
            _progress(s, doc, 60 + int(35 * k / len(candidates)))

        if doc.invoices:
            t = time.perf_counter()
            try:  # semantic search is optional; a missing embedding model must not throw away the extraction
                vecs = embed([" ".join(filter(None, [i.supplier_name, i.customer_name, i.invoice_number, i.source_text[:2000]]))
                              for i in doc.invoices])
                for inv, v in zip(doc.invoices, vecs, strict=True):
                    inv.embedding = v
                status, msg = "ok", None
            except Exception as e:
                status, msg = "failed", f"embedding skipped: {e}"[:2000]
            s.add(ProcessingEvent(document_id=doc.id, stage="embed", status=status, message=msg,
                                  duration_ms=int((time.perf_counter() - t) * 1000)))
            doc.status = "needs_review" if any(i.needs_review for i in doc.invoices) else "done"
        else:
            doc.status, doc.error = "needs_review", "no invoice content found"
        doc.progress = 100
        doc.processing_ms = int((time.perf_counter() - t0) * 1000)
        s.commit()


def mark_failed(doc_id: int, exc: Exception) -> None:
    with SessionLocal() as s:
        doc = s.get(Document, doc_id)
        if doc is None:
            return
        msg = str(exc) if isinstance(exc, ExtractionError) else f"{type(exc).__name__}: {exc}"
        doc.status, doc.error = "failed", msg[:2000]
        s.add(ProcessingEvent(document_id=doc_id, stage=getattr(exc, "stage", "pipeline"), status="failed", message=doc.error))
        s.commit()
