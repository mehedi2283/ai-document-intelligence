"""Turn an uploaded file into page texts (PDF / images, with OCR) or tables (CSV / Excel)."""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
import pandas as pd
import pymupdf as fitz
import pytesseract
from PIL import Image, ImageSequence, UnidentifiedImageError

MIN_TEXT_CHARS = 30  # a PDF page with less embedded text than this is treated as scanned and OCR'd
MAX_GROUP_PAGES = 10  # cap on pages per invoice, so a failed split never sends 1000 pages to the LLM
SHEET_TYPES = ("csv", "xlsx", "xls")

ProgressFn = Callable[[int, int], None] | None


class ExtractionError(Exception):
    """Permanent failure: the file is unreadable, so retrying will not help."""


@dataclass
class PageText:
    page_no: int
    text: str
    ocr_used: bool = False
    ocr_confidence: float | None = None


_MAGIC = [
    (b"%PDF", "pdf"),
    (b"\x89PNG\r\n\x1a\n", "png"),
    (b"\xff\xd8\xff", "jpg"),
    (b"II*\x00", "tiff"),
    (b"MM\x00*", "tiff"),
    (b"\xd0\xcf\x11\xe0", "xls"),  # OLE2 container used by legacy .xls
]


def detect_type(head: bytes, filename: str) -> str:
    """Decide the file type from its first bytes; the extension alone is never trusted."""
    for sig, ftype in _MAGIC:
        if head.startswith(sig):
            return ftype
    ext = Path(filename).suffix.lower()
    if head.startswith(b"PK\x03\x04") and ext == ".xlsx":
        return "xlsx"
    if ext == ".csv" and head and b"\x00" not in head:
        return "csv"
    raise ExtractionError("unsupported or unrecognised file type (allowed: PDF, JPG, PNG, TIFF, XLSX, XLS, CSV)")


# ---------- OCR ----------

def _preprocess(img: Image.Image) -> np.ndarray:
    a = np.array(img.convert("L"))
    if min(a.shape) < 1000:  # small or low-DPI scans: upscale so Tesseract sees bigger glyphs
        a = cv2.resize(a, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
    a = cv2.medianBlur(a, 3)  # removes salt-and-pepper scan noise
    _, a = cv2.threshold(a, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    return a


def ocr_image(img: Image.Image) -> tuple[str, float | None]:
    """Returns (text, mean word confidence 0..1)."""
    d = pytesseract.image_to_data(_preprocess(img), output_type=pytesseract.Output.DICT)
    lines: dict[tuple, list[str]] = {}
    confs = []
    for i, word in enumerate(d["text"]):
        if not word.strip():
            continue
        lines.setdefault((d["block_num"][i], d["par_num"][i], d["line_num"][i]), []).append(word)
        if float(d["conf"][i]) >= 0:
            confs.append(float(d["conf"][i]))
    text = "\n".join(" ".join(words) for words in lines.values())
    return text, (round(sum(confs) / len(confs) / 100, 3) if confs else None)


# ---------- PDF / images ----------

def extract_pages(path: str, ftype: str, on_page: ProgressFn = None) -> list[PageText]:
    if ftype == "pdf":
        return _pdf_pages(path, on_page)
    if ftype in ("png", "jpg", "tiff"):
        return _image_pages(path, on_page)
    raise ExtractionError(f"not a page-based file type: {ftype}")


def _pdf_pages(path: str, on_page: ProgressFn) -> list[PageText]:
    try:
        doc = fitz.open(path)
    except Exception as e:
        raise ExtractionError(f"corrupted or unreadable PDF: {e}") from e
    with doc:
        if doc.needs_pass:
            raise ExtractionError("PDF is password-protected")
        n = doc.page_count
        if n == 0:
            raise ExtractionError("PDF has no readable pages")
        # shortcut: pages run sequentially in one task; fan out page batches with a Celery group if OCR of 1000-page scans is too slow.
        pages = []
        for i in range(n):
            try:
                page = doc.load_page(i)
                text = page.get_text("text")
                if len(text.strip()) >= MIN_TEXT_CHARS:
                    pages.append(PageText(i + 1, text))
                else:
                    pix = page.get_pixmap(dpi=300, colorspace=fitz.csGRAY)
                    t, c = ocr_image(Image.frombytes("L", (pix.width, pix.height), pix.samples))
                    pages.append(PageText(i + 1, t, True, c))
            except (RuntimeError, ValueError):  # one damaged page must not sink a 1000-page file
                pages.append(PageText(i + 1, "", False, 0.0))
            if on_page:
                on_page(i + 1, n)
    if not any(p.text.strip() for p in pages):
        raise ExtractionError("no text could be read from any page")
    return pages


def _image_pages(path: str, on_page: ProgressFn) -> list[PageText]:
    try:
        with Image.open(path) as im:
            frames = [f.copy() for f in ImageSequence.Iterator(im)]  # multi-page TIFF => several frames
    except (UnidentifiedImageError, OSError) as e:
        raise ExtractionError(f"corrupted or unreadable image: {e}") from e
    pages = []
    for i, frame in enumerate(frames, 1):
        text, conf = ocr_image(frame)
        pages.append(PageText(i, text, True, conf))
        if on_page:
            on_page(i, len(frames))
    return pages


# Spaces/tabs only, not any whitespace: the number must be on the same line, or "INVOICE" in a letterhead matches the address below it
INVOICE_NO_RE = re.compile(r"invoice[ \t]*(?:no\.?|number|num\.?|#|id)?[ \t]*[:#.]?[ \t]*([A-Z0-9][A-Z0-9\-/]*\d[A-Z0-9\-/]*)", re.I)


def find_invoice_number(text: str) -> str | None:
    for m in INVOICE_NO_RE.finditer(text):
        if len(m.group(1)) >= 3:
            return m.group(1).upper()
    return None


def split_invoices(pages: list[PageText]) -> list[list[PageText]]:
    """Group consecutive pages into invoices: a page with a new invoice number starts a new group."""
    # shortcut: regex-based split; add an LLM "same invoice?" check for pages where the number is missing if accuracy needs it.
    groups: list[list[PageText]] = []
    current = None
    for p in pages:
        no = find_invoice_number(p.text)
        if not groups or (no and no != current) or len(groups[-1]) >= MAX_GROUP_PAGES:
            groups.append([p])
        else:
            groups[-1].append(p)
        if no:
            current = no
    return groups


# ---------- spreadsheets ----------

ALIASES = {
    "invoice_number": ["invoice_number", "invoice no", "invoice #", "invoice", "inv no", "invoice id", "invoice number", "inv #"],
    "invoice_date": ["invoice_date", "date", "invoice date", "issue date"],
    "supplier_name": ["supplier", "vendor", "supplier_name", "seller", "vendor name", "supplier name"],
    "customer_name": ["customer", "client", "buyer", "customer_name", "bill to", "customer name"],
    "subtotal": ["subtotal", "sub total", "net", "net amount"],
    "tax": ["tax", "vat", "gst", "tax amount"],
    "total": ["total", "grand total", "total amount", "amount due", "gross"],
    "currency": ["currency", "ccy"],
    "description": ["description", "item", "product", "line item", "item description"],
    "quantity": ["quantity", "qty"],
    "unit_price": ["unit_price", "unit price", "price", "rate"],
    "amount": ["amount", "line_total", "line total", "line amount"],
}
HEADER_FIELDS = ("invoice_date", "supplier_name", "customer_name", "subtotal", "tax", "total", "currency")


def _norm(s) -> str:
    return re.sub(r"[^a-z0-9#]+", " ", str(s).lower()).strip()


_ALIAS = {_norm(a): field for field, names in ALIASES.items() for a in names}


def _canon(header) -> str | None:
    return _ALIAS.get(_norm(header))


def _val(x) -> str | None:
    if x is None or (not isinstance(x, str) and pd.isna(x)):
        return None
    s = str(x).strip()
    return s or None


def _with_header(raw: pd.DataFrame) -> pd.DataFrame:
    """Find the header row (sheets often start with title rows) and use it as column names."""
    raw = raw.dropna(how="all").dropna(axis=1, how="all").reset_index(drop=True)
    if raw.empty:
        return raw
    hdr = next((i for i in range(min(10, len(raw))) if sum(_canon(v) is not None for v in raw.iloc[i]) >= 2), 0)
    df = raw.iloc[hdr + 1:].reset_index(drop=True)
    df.columns = [str(v).strip() if _val(v) else f"col{n}" for n, v in enumerate(raw.iloc[hdr])]
    return df


def read_tables(path: str, ftype: str) -> dict[str, pd.DataFrame]:
    try:
        if ftype == "csv":
            try:
                raw = {"csv": pd.read_csv(path, header=None, dtype=str, sep=None, engine="python", encoding="utf-8-sig")}
            except UnicodeDecodeError:
                raw = {"csv": pd.read_csv(path, header=None, dtype=str, sep=None, engine="python", encoding="latin-1")}
        else:
            raw = pd.read_excel(path, sheet_name=None, header=None, dtype=str, engine="openpyxl" if ftype == "xlsx" else "xlrd")
    except Exception as e:
        raise ExtractionError(f"corrupted or unreadable spreadsheet: {e}") from e
    tables = {str(name): _with_header(df) for name, df in raw.items()}
    tables = {name: df for name, df in tables.items() if not df.empty}
    if not tables:
        raise ExtractionError("spreadsheet contains no data")
    return tables


def sheet_text(name: str, df: pd.DataFrame) -> str:
    return f"Sheet: {name}\n{df.to_csv(index=False)}"


def invoices_from_table(df: pd.DataFrame) -> list[dict] | None:
    """Map a table with recognisable columns straight to invoices (no LLM). None if no invoice-number column."""
    cols: dict[str, str] = {}
    for c in df.columns:
        f = _canon(c)
        if f and f not in cols:
            cols[f] = c
    if "invoice_number" not in cols:
        return None
    key = df[cols["invoice_number"]].map(_val).ffill()  # rows below an invoice number belong to it
    groups: dict[str, list] = {}
    for idx, k in key.items():
        if k is not None and not (isinstance(k, float) and pd.isna(k)):
            groups.setdefault(k, []).append(idx)
    out = []
    for number, idxs in groups.items():
        grp = df.loc[idxs]
        inv = {"invoice_number": number, "uncertain_fields": []}
        for f in HEADER_FIELDS:
            inv[f] = next((v for v in grp[cols[f]].map(_val) if v), None) if f in cols else None
        items = []
        for _, row in grp.iterrows():
            li = {k: (_val(row[cols[k]]) if k in cols else None) for k in ("description", "quantity", "unit_price", "amount")}
            if li["description"] or li["amount"]:
                items.append(li)
        inv["line_items"] = items
        out.append(inv)
    return out
