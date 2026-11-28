"""Generate the labeled evaluation dataset: 34 invoices in 28 files, with the correct answers in labels.json.

Covers digital PDFs, multi-invoice PDFs, clean scans, poor scans, an Excel file and a corrupted file,
with varied suppliers, currencies, tax rates and date formats, and planted errors that validation must catch.
Seeded, so every run produces the same files.

Run inside the backend image (it has PyMuPDF, Pillow, numpy, pandas):
  docker compose run --rm --user root -v "<project folder>:/w" -w /w api python eval/make_dataset.py
"""
import json
import random
import sys
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "samples"))
from make_samples import add_invoice, expected, invoice, scanned_pdf

OUT = Path(__file__).parent / "dataset"
rng = random.Random(2024)

SUPPLIERS = [
    ("Northwind Office Supplies Ltd", "USD"), ("Bright Lights Electrical GmbH", "EUR"), ("Litware Print & Paper", "GBP"),
    ("Fabrikam Cleaning Services", "USD"), ("Tailspin Courier Co", "USD"), ("Wingtip IT Hardware", "USD"),
    ("Adventure Works Catering", "USD"), ("Proseware Security Ltd", "GBP"), ("Coho Vineyard Supplies", "EUR"),
    ("Alpine Ski House AG", "CHF"), ("Woodgrove Facilities Ltd", "GBP"), ("Blue Yonder Logistics", "USD"),
]
CUSTOMERS = ["Contoso Pvt Ltd", "Fourth Coffee", "Relecloud Inc", "Lamna Healthcare", "Trey Research"]
ITEMS = [
    ("Ergonomic office chair", 149.00), ("A4 copy paper (box)", 24.99), ("Toner cartridge black", 86.00),
    ("LED panel 60x60", 32.00), ("Installation labour (hours)", 55.00), ("Monthly office cleaning", 500.00),
    ("Same-day delivery", 18.50), ("Laptop 14in i7", 1199.00), ("Docking station", 189.00),
    ("Lunch buffet (people)", 12.00), ("Coffee service", 60.00), ("CCTV maintenance visit", 220.00),
    ("Access cards", 3.40), ("Window cleaning", 145.00), ("Server rack rental (month)", 310.00), ("Pallet storage (week)", 27.75),
]
TAX = {"USD": [0.0, 0.05, 0.08, 0.10], "EUR": [0.19, 0.21], "GBP": [0.20], "CHF": [0.081]}
DATE_STYLES = [
    lambda d: d.isoformat(),                       # 2024-03-05
    lambda d: f"{d.day} {d.strftime('%B %Y')}",    # 5 March 2024
    lambda d: f"{d.strftime('%B')} {d.day}, {d.year}",  # March 5, 2024
]

counter = iter(range(5001, 9999))


def make(planted=None):
    supplier, currency = rng.choice(SUPPLIERS)
    picks = rng.sample(ITEMS, rng.randint(1, 4))
    items = [(d, rng.randint(1, 12), p) for d, p in picks]
    rate = rng.choice(TAX[currency])
    day = date(2024, 1, 1) + timedelta(days=rng.randint(0, 330))
    no = f"INV-2024-{next(counter)}"
    total_sum = round(sum(round(q * p, 2) for _, q, p in items), 2)
    kw = {}
    if planted == "total_mismatch":
        sub = total_sum
        tax = round(sub * rate, 2)
        kw = {"total": round(sub + tax + rng.choice([5, 10, 25, 49.5]), 2)}
    elif planted == "line_items_mismatch":
        sub = round(total_sum + rng.choice([10, 20, 35]), 2)
        tax = round(sub * rate, 2)
        kw = {"subtotal": sub, "tax": tax, "total": round(sub + tax, 2)}
    inv = invoice(no, None if planted == "missing_date" else day.isoformat(), supplier, rng.choice(CUSTOMERS), items, rate, currency, **kw)
    if inv["invoice_date"]:
        inv["date_text"] = rng.choice(DATE_STYLES)(day)
    return inv


def label(inv, planted=None):
    rule = {"total_mismatch": "total_mismatch", "line_items_mismatch": "line_items_mismatch",
            "missing_date": "missing_field:invoice_date"}.get(planted)
    return expected(inv, planted=[rule] if rule else [])


def main():
    OUT.mkdir(exist_ok=True)
    for old in OUT.iterdir():
        old.unlink()
    # 6 planted errors spread over the kinds of file: 2 of each type
    plan = ["total_mismatch", "line_items_mismatch", "missing_date"] * 2
    labels = {}

    def add(name, kind, invs_with_errors, writer):
        writer(OUT / name, [i for i, _ in invs_with_errors])
        labels[name] = {"kind": kind, "invoices": [label(i, e) for i, e in invs_with_errors]}

    def digital(path, invs):
        doc = pymupdf.open()
        for inv in invs:
            add_invoice(doc, inv)
        doc.save(path)

    for n in range(10):
        e = plan.pop() if n % 4 == 0 and plan else None
        inv = make(e)
        add(f"digital_{n + 1:02d}.pdf", "digital", [(inv, e)], digital)

    for n in range(2):
        e = plan.pop() if plan else None
        invs = [(make(e), e), (make(), None), (make(), None)]
        add(f"multi_{n + 1:02d}.pdf", "multi_invoice_pdf", invs, digital)

    for n in range(8):
        e = plan.pop() if n % 4 == 1 and plan else None
        inv = make(e)
        add(f"scan_{n + 1:02d}.pdf", "scan", [(inv, e)],
            lambda p, i: scanned_pdf(i[0], p, dpi=200, angle=rng.uniform(-1.5, 1.5), noise=12, blur=0.4))

    for n in range(6):
        e = plan.pop() if n == 2 and plan else None
        inv = make(e)
        add(f"poor_scan_{n + 1:02d}.pdf", "poor_scan", [(inv, e)],
            lambda p, i: scanned_pdf(i[0], p, dpi=120, angle=rng.uniform(-3, 3), noise=35, blur=0.8))

    sheet_invs = [make() for _ in range(4)]
    rows = [{"Invoice No": i["invoice_number"], "Date": i["invoice_date"], "Supplier": i["supplier_name"], "Customer": i["customer_name"],
             "Description": d, "Qty": q, "Unit Price": p, "Amount": a, "Subtotal": i["subtotal"], "Tax": i["tax"], "Total": i["total"],
             "Currency": i["currency"]} for i in sheet_invs for d, q, p, a in i["line_items"]]
    pd.DataFrame(rows).to_excel(OUT / "ledger.xlsx", sheet_name="Ledger", index=False)
    labels["ledger.xlsx"] = {"kind": "spreadsheet", "invoices": [label(i) for i in sheet_invs]}

    (OUT / "corrupted.pdf").write_bytes(b"%PDF-1.4\n" + bytes(rng.randrange(256) for _ in range(2000)))
    labels["corrupted.pdf"] = {"kind": "corrupted", "invoices": [], "expect_failed": True}

    assert not plan, f"unplaced errors: {plan}"
    (OUT / "labels.json").write_text(json.dumps(labels, indent=2), encoding="utf-8")
    n_inv = sum(len(v["invoices"]) for v in labels.values())
    print(f"{len(labels)} files, {n_inv} invoices, {sum(bool(i['planted']) for v in labels.values() for i in v['invoices'])} planted errors")


if __name__ == "__main__":
    main()
