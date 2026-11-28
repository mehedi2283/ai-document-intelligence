import hashlib
import hmac
from contextlib import asynccontextmanager
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import Depends, FastAPI, File, Header, HTTPException, Query, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from .config import settings
from .db import get_db, init_db
from .extractors import SHEET_TYPES, ExtractionError, detect_type
from .models import INV_FIELDS, Correction, Document, Invoice
from .pipeline import invoice_data, revalidate, to_columns
from .preview import find_boxes, render_png, sheet_table
from .search import embed
from .worker import process_document

DB = Annotated[Session, Depends(get_db)]


def require_api_key(x_api_key: str | None = Header(None)):
    if settings.api_key and not hmac.compare_digest(x_api_key or "", settings.api_key):
        raise HTTPException(401, "invalid or missing X-API-Key")


@asynccontextmanager
async def lifespan(_):
    init_db()
    yield


app = FastAPI(title="Document Intelligence API", lifespan=lifespan, dependencies=[Depends(require_api_key)])
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins.split(","), allow_methods=["*"], allow_headers=["*"])


# ---------- serializers ----------

def doc_out(d: Document, detail: bool = False) -> dict:
    out = {k: getattr(d, k) for k in ("id", "filename", "file_type", "size_bytes", "page_count", "status", "progress",
                                       "error", "processing_ms", "created_at", "updated_at")}
    if detail:
        out["events"] = [{"stage": e.stage, "status": e.status, "duration_ms": e.duration_ms, "message": e.message,
                          "created_at": e.created_at} for e in d.events]
        out["invoice_count"] = len(d.invoices)
    return out


def inv_out(i: Invoice, full: bool = True) -> dict:
    out = {"id": i.id, "document_id": i.document_id, "filename": i.document.filename, "source_ref": i.source_ref,
           **{f: getattr(i, f) for f in INV_FIELDS}, "extraction_method": i.extraction_method,
           "needs_review": i.needs_review}
    if full:
        out["field_confidence"] = i.field_confidence
        out["line_items"] = [{"description": li.description, "quantity": li.quantity, "unit_price": li.unit_price,
                              "amount": li.amount} for li in i.line_items]
        out["issues"] = [{"rule": v.rule, "severity": v.severity, "field": v.field, "message": v.message} for v in i.issues]
        out["corrections"] = [{"field": c.field, "old_value": c.old_value, "new_value": c.new_value,
                               "created_at": c.created_at} for c in i.corrections]
    return out


def _get(db: Session, model, obj_id: int):
    obj = db.get(model, obj_id)
    if obj is None:
        raise HTTPException(404, f"{model.__name__} {obj_id} not found")
    return obj


# ---------- upload ----------

def _store(f: UploadFile, db: Session) -> Document:
    name = Path(f.filename or "upload").name[:255]
    dest = Path(settings.upload_dir)
    dest.mkdir(parents=True, exist_ok=True)
    tmp = dest / f"{uuid4().hex}.part"
    limit = settings.max_upload_mb * 1024 * 1024
    h, size, head = hashlib.sha256(), 0, b""
    try:
        with tmp.open("wb") as out:
            while chunk := f.file.read(1 << 20):
                head = head or chunk[:16]
                size += len(chunk)
                if size > limit:
                    raise ExtractionError(f"file exceeds {settings.max_upload_mb} MB")
                h.update(chunk)
                out.write(chunk)
        if size == 0:
            raise ExtractionError("empty file")
        ftype = detect_type(head, name)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    final = tmp.with_suffix(f".{ftype}")
    tmp.rename(final)
    doc = Document(filename=name, file_type=ftype, storage_path=str(final), sha256=h.hexdigest(), size_bytes=size)
    db.add(doc)
    db.commit()
    return doc


@app.post("/documents", status_code=201)
def upload_documents(files: Annotated[list[UploadFile], File()], db: DB):
    """Upload one or more files. Each is validated and queued; rejected files are reported, not fatal."""
    results = []
    for f in files:
        try:
            doc = _store(f, db)
        except ExtractionError as e:
            results.append({"filename": f.filename, "error": str(e)})
            continue
        process_document.delay(doc.id)
        results.append(doc_out(doc))
    return results


# ---------- documents ----------

@app.get("/documents")
def list_documents(db: DB, status: str | None = None, q: str | None = None, limit: int = Query(50, le=200), offset: int = 0):
    stmt = select(Document).order_by(Document.id.desc()).limit(limit).offset(offset)
    if status:
        stmt = stmt.where(Document.status == status)
    if q:
        stmt = stmt.where(Document.filename.ilike(f"%{q}%"))
    return [doc_out(d) for d in db.scalars(stmt)]


@app.get("/documents/stats")
def document_stats(db: DB):
    """Document counts per status, for the inbox filter tabs."""
    counts = dict(db.execute(select(Document.status, func.count()).group_by(Document.status)).all())
    return {"total": sum(counts.values()), **{s: counts.get(s, 0) for s in ("queued", "processing", "done", "needs_review", "failed")}}


@app.get("/documents/{doc_id}")
def get_document(doc_id: int, db: DB):
    return doc_out(_get(db, Document, doc_id), detail=True)


@app.get("/documents/{doc_id}/invoices")
def get_document_invoices(doc_id: int, db: DB):
    return [inv_out(i) for i in _get(db, Document, doc_id).invoices]


@app.get("/documents/{doc_id}/pages")
def get_document_pages(doc_id: int, db: DB):
    """Extracted text per page; spreadsheet pages also come back as a table."""
    return [{"page_no": p.page_no, "text": p.text, "ocr_used": p.ocr_used, "ocr_confidence": p.ocr_confidence,
             "table": sheet_table(p.text)} for p in _get(db, Document, doc_id).pages]


def _page_doc(db: Session, doc_id: int) -> Document:
    doc = _get(db, Document, doc_id)
    if doc.file_type in SHEET_TYPES:
        raise HTTPException(404, "spreadsheets have no page images")
    return doc


@app.get("/documents/{doc_id}/pages/{page_no}/image")
def page_image(doc_id: int, page_no: int, db: DB):
    """The original page as a PNG, so reviewers see the document itself."""
    doc = _page_doc(db, doc_id)
    try:
        png = render_png(doc.storage_path, doc.file_type, page_no)
    except (ValueError, RuntimeError, OSError) as e:
        raise HTTPException(404, f"page {page_no} can't be shown: {e}") from e
    return Response(png, media_type="image/png", headers={"Cache-Control": "private, max-age=3600"})


@app.get("/documents/{doc_id}/pages/{page_no}/find")
def page_find(doc_id: int, page_no: int, db: DB, q: Annotated[str, Query(min_length=1, max_length=200)]):
    """Where a value appears on the page, as boxes in page fractions [x0, y0, x1, y1]."""
    doc = _page_doc(db, doc_id)
    try:
        return {"boxes": find_boxes(doc.storage_path, doc.file_type, page_no, q)}
    except (ValueError, RuntimeError, OSError) as e:
        raise HTTPException(404, f"page {page_no} can't be searched: {e}") from e


@app.delete("/documents/{doc_id}", status_code=204)
def delete_document(doc_id: int, db: DB):
    """Permanently delete a document, everything extracted from it, and the stored file."""
    doc = _get(db, Document, doc_id)
    if doc.status in ("queued", "processing"):
        raise HTTPException(409, "document is still processing; delete it once it has finished")
    path = Path(doc.storage_path)
    db.delete(doc)
    db.commit()
    path.unlink(missing_ok=True)
    return Response(status_code=204)


@app.post("/documents/{doc_id}/reprocess", status_code=202)
def reprocess(doc_id: int, db: DB):
    doc = _get(db, Document, doc_id)
    if doc.status in ("queued", "processing"):
        raise HTTPException(409, "document is already queued or processing")
    doc.status, doc.progress, doc.error = "queued", 0, None
    db.commit()
    process_document.delay(doc.id)
    return doc_out(doc)


# ---------- invoices ----------

@app.get("/invoices/{inv_id}")
def get_invoice(inv_id: int, db: DB):
    return inv_out(_get(db, Invoice, inv_id))


class InvoicePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    invoice_number: str | None = None
    invoice_date: str | None = None
    supplier_name: str | None = None
    customer_name: str | None = None
    subtotal: str | float | None = None
    tax: str | float | None = None
    total: str | float | None = None
    currency: str | None = None


@app.patch("/invoices/{inv_id}")
def correct_invoice(inv_id: int, patch: InvoicePatch, db: DB):
    """Manual correction: stores an audit record per changed field, then re-runs validation."""
    inv = _get(db, Invoice, inv_id)
    changes = patch.model_dump(exclude_unset=True)
    if not changes:
        raise HTTPException(422, "no fields to update")
    typed = to_columns(changes)
    bad = [f for f, v in changes.items() if v not in (None, "") and typed[f] is None]
    if bad:
        raise HTTPException(422, f"invalid value for: {', '.join(bad)}")
    conf = dict(inv.field_confidence or {})
    for f in changes:
        old, new = getattr(inv, f), typed[f]
        if old != new:
            inv.corrections.append(Correction(field=f, old_value=None if old is None else str(old),
                                              new_value=None if new is None else str(new)))
            setattr(inv, f, new)
        conf[f] = 1.0  # human-verified
    inv.field_confidence = conf
    revalidate(db, inv, invoice_data(inv))
    doc = inv.document
    if doc.status in ("done", "needs_review"):
        doc.status = "needs_review" if any(i.needs_review for i in doc.invoices) else "done"
    db.commit()
    return inv_out(inv)


@app.get("/invoices/{inv_id}/crossverify")
def cross_verify(inv_id: int, db: DB):
    """Compare this invoice with every other record of the same invoice number (PDF vs PDF, PDF vs Excel/CSV)."""
    inv = _get(db, Invoice, inv_id)
    if not inv.invoice_number:
        return {"invoice_id": inv.id, "matches": []}
    others = db.scalars(select(Invoice).where(func.lower(Invoice.invoice_number) == inv.invoice_number.lower(),
                                              Invoice.id != inv.id))
    matches = []
    for o in others:
        diffs = []
        for f in ("invoice_date", "supplier_name", "customer_name", "subtotal", "tax", "total", "currency"):
            a, b = getattr(inv, f), getattr(o, f)
            if a is None or b is None:
                continue
            same = a.strip().lower() == b.strip().lower() if isinstance(a, str) else a == b
            if not same:
                diffs.append({"field": f, "this": a, "other": b})
        matches.append({"invoice_id": o.id, "document_id": o.document_id, "filename": o.document.filename,
                        "file_type": o.document.file_type, "consistent": not diffs, "mismatches": diffs})
    return {"invoice_id": inv.id, "matches": matches}


# ---------- search ----------

@app.get("/search")
def search(db: DB, q: str = "", mode: Literal["keyword", "semantic"] = "keyword", supplier: str | None = None,
           date_from: date | None = None, date_to: date | None = None, min_total: Decimal | None = None,
           max_total: Decimal | None = None, needs_review: bool | None = None, limit: int = Query(20, le=100)):
    filters = []
    if supplier:
        filters.append(Invoice.supplier_name.ilike(f"%{supplier}%"))
    if date_from:
        filters.append(Invoice.invoice_date >= date_from)
    if date_to:
        filters.append(Invoice.invoice_date <= date_to)
    if min_total is not None:
        filters.append(Invoice.total >= min_total)
    if max_total is not None:
        filters.append(Invoice.total <= max_total)
    if needs_review is not None:
        filters.append(Invoice.needs_review == needs_review)

    q = q.strip()
    if q and mode == "semantic":
        dist = Invoice.embedding.cosine_distance(embed([q])[0])
        rows = db.execute(select(Invoice, dist).where(Invoice.embedding.is_not(None), *filters).order_by(dist).limit(limit))
        return [{**inv_out(i, full=False), "score": round(1 - float(d), 4)} for i, d in rows]
    stmt = select(Invoice).where(*filters)
    if q:
        tsq = func.websearch_to_tsquery("simple", q)
        stmt = stmt.where(or_(Invoice.search_tsv.op("@@")(tsq), Invoice.invoice_number.ilike(f"%{q}%"))) \
                   .order_by(func.ts_rank(Invoice.search_tsv, tsq).desc(), Invoice.id.desc())
    else:
        stmt = stmt.order_by(Invoice.id.desc())
    return [{**inv_out(i, full=False), "score": None} for i in db.scalars(stmt.limit(limit))]


@app.get("/health")
def health():
    return {"ok": True}
