"""Show the original document to a reviewer: page images, where a value sits on a page, and spreadsheet tables."""
import csv
import io
import re
from functools import lru_cache

import pymupdf
import pytesseract
from PIL import Image, ImageSequence

from .extractors import MIN_TEXT_CHARS
from .validation import to_decimal

DPI = 110  # sharp enough to read on screen, small enough to load fast
MAX_SHEET_ROWS = 500


def render_png(path: str, ftype: str, page_no: int, scale: int = 1) -> bytes:
    """PNG of one page (PDF) or frame (image). ValueError if the page doesn't exist."""
    if ftype == "pdf":
        with pymupdf.open(path) as doc:
            if not 1 <= page_no <= doc.page_count:
                raise ValueError(f"page {page_no} does not exist")
            return doc.load_page(page_no - 1).get_pixmap(dpi=DPI * scale).tobytes("png")
    with Image.open(path) as im:
        frame = next((f.convert("RGB") for i, f in enumerate(ImageSequence.Iterator(im), 1) if i == page_no), None)
    if frame is None:
        raise ValueError(f"page {page_no} does not exist")
    frame.thumbnail((1400 * scale, 2000 * scale))
    buf = io.BytesIO()
    frame.save(buf, "PNG")
    return buf.getvalue()


def variants(q: str) -> list[str]:
    """Ways a value may be printed: 1711.6 may appear as 1,711.60 on the page."""
    q = q.strip()
    out = {q}
    if re.fullmatch(r"-?[\d,]*\.?\d+", q):
        d = to_decimal(q)
        if d is not None:
            out |= {f"{d:,.2f}", f"{d:.2f}", f"{d.normalize():f}"}
    return [v for v in out if len(v) >= 2]


def _norm(word: str) -> str:
    return re.sub(r"[^\w.,/-]", "", word).strip(".,:;").lower()


@lru_cache(maxsize=64)
def _ocr_words(path: str, ftype: str, page_no: int) -> tuple:
    """(text, x0, y0, x1, y1) per word, with coordinates as fractions of the rendered page."""
    img = Image.open(io.BytesIO(render_png(path, ftype, page_no, scale=2)))  # small print needs more pixels than the screen view
    d = pytesseract.image_to_data(img, output_type=pytesseract.Output.DICT)
    w, h = img.size
    return tuple(
        (d["text"][i], d["left"][i] / w, d["top"][i] / h, (d["left"][i] + d["width"][i]) / w, (d["top"][i] + d["height"][i]) / h)
        for i in range(len(d["text"]))
        if _norm(d["text"][i])  # symbol-only words like "&" are skipped on both sides of the match
    )


def _match_words(words, values: list[str]) -> list[list[float]]:
    boxes = []
    for v in values:
        toks = [t for t in (_norm(x) for x in v.split()) if t]
        if not toks:
            continue
        for i in range(len(words) - len(toks) + 1):
            span = words[i:i + len(toks)]
            exact = all(_norm(w[0]) == t for w, t in zip(span, toks, strict=True))
            inside = len(toks) == 1 and len(toks[0]) >= 3 and toks[0] in _norm(span[0][0])  # OCR glues "GBP862.62"
            if exact or inside:
                boxes.append([min(w[1] for w in span), min(w[2] for w in span), max(w[3] for w in span), max(w[4] for w in span)])
    return boxes


def find_boxes(path: str, ftype: str, page_no: int, q: str) -> list[list[float]]:
    """Where `q` appears on the page, as [x0, y0, x1, y1] fractions of the page size."""
    values = variants(q)
    if ftype == "pdf":
        with pymupdf.open(path) as doc:
            if not 1 <= page_no <= doc.page_count:
                raise ValueError(f"page {page_no} does not exist")
            page = doc.load_page(page_no - 1)
            if len(page.get_text("text").strip()) >= MIN_TEXT_CHARS:  # digital page: exact text positions
                w, h = page.rect.width, page.rect.height
                boxes = [[r.x0 / w, r.y0 / h, r.x1 / w, r.y1 / h] for v in values for r in page.search_for(v)]
                return _dedupe(boxes)
    return _dedupe(_match_words(_ocr_words(path, ftype, page_no), values))  # scanned: OCR word positions


def _dedupe(boxes):
    seen, out = set(), []
    for b in boxes:
        key = tuple(round(x, 3) for x in b)
        if key not in seen:
            seen.add(key)
            out.append([round(x, 4) for x in b])
    return out


def sheet_table(text: str) -> dict | None:
    """Turn a stored sheet page ('Sheet: name' + CSV) back into columns and rows."""
    if not text.startswith("Sheet: "):
        return None
    head, _, body = text.partition("\n")
    rows = list(csv.reader(io.StringIO(body)))
    data = rows[1:]
    return {"name": head[len("Sheet: "):], "columns": rows[0] if rows else [], "rows": data[:MAX_SHEET_ROWS], "total_rows": len(data)}
