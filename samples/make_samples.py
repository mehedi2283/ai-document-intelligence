"""Generate test invoices covering the assignment's scenarios, plus expected.json (the correct answers).

Run inside the backend image (it has PyMuPDF, Pillow, numpy, pandas):
  docker compose run --rm --user root -v "<this folder>:/out" api python /out/make_samples.py
"""
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pymupdf
from PIL import Image, ImageFilter

OUT = Path(__file__).parent


def money(x):
    return f"{x:,.2f}"


def invoice(no, date, supplier, customer, items, tax_rate, currency, subtotal=None, tax=None, total=None):
    """items: (description, qty, unit_price). Totals default to the correct values; pass them to plant errors."""
    lines = [(d, q, p, round(q * p, 2)) for d, q, p in items]
    sub = round(sum(a for *_, a in lines), 2) if subtotal is None else subtotal
    tx = round(sub * tax_rate, 2) if tax is None else tax
    tot = round(sub + tx, 2) if total is None else total
    return {"invoice_number": no, "invoice_date": date, "supplier_name": supplier, "customer_name": customer,
            "currency": currency, "tax_rate": tax_rate, "line_items": lines, "subtotal": sub, "tax": tx, "total": tot}


def draw_header(page, inv, show_date=True):
    supplier = inv["supplier_name"]
    page.insert_text((50, 60), supplier, fontsize=16, fontname="hebo")
    page.insert_text((50, 78), "221 Harbour Road, Suite 4", fontsize=9)
    page.insert_text((400, 60), "INVOICE", fontsize=20, fontname="hebo")
    page.insert_text((400, 85), f"Invoice No: {inv['invoice_number']}", fontsize=10)
    if show_date and inv["invoice_date"]:
        page.insert_text((400, 100), f"Invoice Date: {inv.get('date_text') or inv['invoice_date']}", fontsize=10)
    page.insert_text((400, 115), f"Currency: {inv['currency']}", fontsize=10)
    page.insert_text((50, 130), "Bill To:", fontsize=10, fontname="hebo")
    page.insert_text((50, 145), inv["customer_name"], fontsize=10)


def draw_items(page, lines, y):
    page.insert_text((50, y), "Description", fontsize=10, fontname="hebo")
    for x, h in ((330, "Qty"), (380, "Unit Price"), (480, "Amount")):
        page.insert_text((x, y), h, fontsize=10, fontname="hebo")
    page.draw_line((50, y + 5), (545, y + 5))
    for d, q, p, a in lines:
        y += 18
        page.insert_text((50, y), d, fontsize=10)
        page.insert_text((330, y), str(q), fontsize=10)
        page.insert_text((380, y), money(p), fontsize=10)
        page.insert_text((480, y), money(a), fontsize=10)
    return y


def draw_totals(page, inv, y):
    y += 30
    pct = f"{inv['tax_rate'] * 100:g}%"
    for label, val in (("Subtotal", inv["subtotal"]), (f"Tax ({pct})", inv["tax"]), ("Total Due", inv["total"])):
        page.insert_text((380, y), f"{label}:", fontsize=10, fontname="hebo" if label == "Total Due" else "helv")
        page.insert_text((480, y), f"{inv['currency']} {money(val)}", fontsize=10)
        y += 16
    page.insert_text((50, 790), "Payment terms: 30 days. Thank you for your business.", fontsize=8)


def add_invoice(doc, inv, show_date=True, split_after=None):
    """Draws one invoice; split_after=n puts lines after n on a continuation page (no invoice number there)."""
    page = doc.new_page()
    draw_header(page, inv, show_date)
    lines = inv["line_items"]
    first, rest = (lines, []) if split_after is None else (lines[:split_after], lines[split_after:])
    y = draw_items(page, first, 190)
    if rest:
        page.insert_text((50, 790), "Continued on next page", fontsize=8)
        page = doc.new_page()
        page.insert_text((50, 60), "Continued - page 2", fontsize=10, fontname="hebo")
        y = draw_items(page, rest, 100)
    draw_totals(page, inv, y)


def scanned_pdf(inv, path, dpi, angle, noise, blur):
    """Render the invoice, degrade it like a real scan, and save an image-only PDF (no text layer)."""
    tmp = pymupdf.open()
    add_invoice(tmp, inv)
    pix = tmp[0].get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY)
    img = Image.frombytes("L", (pix.width, pix.height), pix.samples)
    img = img.rotate(angle, expand=True, fillcolor=255, resample=Image.BICUBIC)
    arr = np.asarray(img, dtype=np.float32) + np.random.default_rng(7).normal(0, noise, (img.height, img.width))
    img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(blur))
    img_path = path.with_suffix(".jpg")
    img.save(img_path, quality=80)  # JPEG keeps scans small, like a real scanner
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_image(page.rect, filename=str(img_path))
    doc.save(path)
    img_path.unlink()


def expected(inv, **notes):
    e = {k: inv[k] for k in ("invoice_number", "invoice_date", "supplier_name", "customer_name", "subtotal", "tax", "total", "currency")}
    e["line_items"] = [{"description": d, "quantity": q, "unit_price": p, "amount": a} for d, q, p, a in inv["line_items"]]
    return {**e, **notes}


def main():
    answers = {}

    # 1. Clean digital invoice: should end as "done" with no issues.
    clean = invoice("INV-2024-1001", "2024-02-05", "Northwind Office Supplies Ltd", "Contoso Pvt Ltd",
                    [("Ergonomic office chair", 4, 149.00), ("Standing desk 140cm", 2, 389.50), ("Monitor arm", 4, 45.25)],
                    0.10, "USD")
    doc = pymupdf.open()
    add_invoice(doc, clean)
    doc.save(OUT / "01_clean_invoice.pdf")
    answers["01_clean_invoice.pdf"] = [expected(clean, expect_issues=[])]

    # 2. Batch of 5 invoices in one 6-page PDF, with planted problems.
    batch = [
        (invoice("INV-2024-2001", "2024-03-01", "Bright Lights Electrical GmbH", "Contoso Pvt Ltd",
                 [("LED panel 60x60", 10, 32.00), ("Installation labour (hours)", 6, 55.00)], 0.19, "EUR"), {}, []),
        (invoice("INV-2024-2002", "2024-03-04", "Fabrikam Cleaning Services", "Contoso Pvt Ltd",
                 [("Monthly office cleaning", 1, 500.00)], 0.10, "USD", total=560.00), {}, ["total_mismatch"]),
        (invoice("INV-2024-2003", None, "Tailspin Courier Co", "Contoso Pvt Ltd",
                 [("Same-day delivery", 12, 18.50)], 0.05, "USD"), {"show_date": False}, ["missing_field:invoice_date"]),
        (invoice("INV-2024-2004", "2024-03-12", "Wingtip IT Hardware", "Contoso Pvt Ltd",
                 [("Laptop 14in i7", 3, 1199.00), ("Docking station", 3, 189.00), ("USB-C cable 2m", 6, 12.50),
                  ("Wireless keyboard", 3, 59.90), ("Wireless mouse", 3, 29.90), ("Extended warranty 3y", 3, 149.00)],
                 0.10, "USD"), {"split_after": 3}, []),
        (invoice("INV-2024-2005", "2024-03-15", "Adventure Works Catering", "Contoso Pvt Ltd",
                 [("Lunch buffet (people)", 20, 12.00), ("Coffee service", 1, 60.00)], 0.10, "USD",
                 subtotal=320.00, tax=32.00, total=352.00), {}, ["line_items_mismatch"]),
    ]
    doc = pymupdf.open()
    for inv, opts, _ in batch:
        add_invoice(doc, inv, **opts)
    doc.save(OUT / "02_batch_5_invoices.pdf")
    answers["02_batch_5_invoices.pdf"] = [expected(inv, expect_issues=iss) for inv, _, iss in batch]

    # 3. Clean scan: image-only PDF, slight tilt and noise -> OCR path.
    scan = invoice("INV-2024-3001", "2024-04-02", "Litware Print & Paper", "Contoso Pvt Ltd",
                   [("A4 copy paper (box)", 15, 24.99), ("Toner cartridge black", 4, 86.00)], 0.20, "GBP")
    scanned_pdf(scan, OUT / "03_scanned_invoice.pdf", dpi=200, angle=1.2, noise=12, blur=0.4)
    answers["03_scanned_invoice.pdf"] = [expected(scan, expect_issues=[], note="OCR")]

    # 4. Poor scan: low resolution, more tilt, heavy noise -> tests OCR clean-up and low-confidence handling.
    poor = invoice("INV-2024-3002", "2024-04-09", "Proseware Security Ltd", "Contoso Pvt Ltd",
                   [("CCTV maintenance visit", 1, 220.00), ("Access cards", 50, 3.40)], 0.20, "GBP")
    scanned_pdf(poor, OUT / "04_poor_quality_scan.pdf", dpi=110, angle=2.5, noise=40, blur=0.9)
    answers["04_poor_quality_scan.pdf"] = [expected(poor, expect_issues=["maybe low_confidence"], note="OCR, degraded")]

    # 5. Excel ledger for cross-verification against 01 and 03 (03's total deliberately differs).
    rows = []
    for inv, total in ((clean, clean["total"]), (scan, 999.99)):
        for d, q, p, a in inv["line_items"]:
            rows.append({"Invoice No": inv["invoice_number"], "Date": inv["invoice_date"], "Supplier": inv["supplier_name"],
                         "Customer": inv["customer_name"], "Description": d, "Qty": q, "Unit Price": p, "Amount": a,
                         "Subtotal": inv["subtotal"], "Tax": inv["tax"], "Total": total, "Currency": inv["currency"]})
    pd.DataFrame(rows).to_excel(OUT / "05_ledger_for_crossverify.xlsx", sheet_name="March ledger", index=False)
    answers["05_ledger_for_crossverify.xlsx"] = "INV-2024-1001 matches 01 (consistent); INV-2024-3001 total 999.99 vs 03 -> mismatch"

    # 6. Corrupted PDF: should fail with a clear error, not crash.
    (OUT / "06_corrupted.pdf").write_bytes(b"%PDF-1.4\n1 0 obj << /Type /Catalog >>\n" + bytes(range(256)) * 4)
    answers["06_corrupted.pdf"] = "status=failed with a readable error"

    (OUT / "expected.json").write_text(json.dumps(answers, indent=2))
    print("\n".join(sorted(p.name for p in OUT.iterdir() if p.name != "make_samples.py")))


if __name__ == "__main__":
    main()
