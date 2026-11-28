"""Rule-based checks on extracted invoice data. Pure functions: no DB, no I/O."""
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

REQUIRED = ("invoice_number", "invoice_date", "supplier_name", "total")
TOL = Decimal("0.01")
LOW_CONFIDENCE = 0.7
LABELS = {"invoice_number": "Invoice number", "invoice_date": "Invoice date", "supplier_name": "Supplier", "customer_name": "Customer",
          "subtotal": "Subtotal", "tax": "Tax", "total": "Total", "currency": "Currency", "line_items": "Line items"}


def to_decimal(value) -> Decimal | None:
    """'1,234.50', '$ 99', '(12.00)', '1.234,56', 12.5 -> Decimal. None if not a number."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float, Decimal)):
        return Decimal(str(value))
    s = str(value).strip()
    neg = s.startswith("(") and s.endswith(")") or s.startswith("-")
    s = re.sub(r"[^\d.,]", "", s)
    if not s or not re.search(r"\d", s):
        return None
    if "," in s and "." in s:  # the later separator is the decimal one
        s = s.replace(",", "") if s.rfind(".") > s.rfind(",") else s.replace(".", "").replace(",", ".")
    elif "," in s:
        head, _, tail = s.rpartition(",")
        s = f"{head.replace(',', '')}.{tail}" if len(tail) == 2 else s.replace(",", "")
    if s.count(".") > 1:
        return None
    try:
        d = Decimal(s)
    except InvalidOperation:
        return None
    return -d if neg else d


def parse_date(value) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    s = str(value).strip()
    m = re.match(r"^(\d{4}-\d{2}-\d{2})", s)  # ISO, also Excel's '2024-01-15 00:00:00'
    try:
        return date.fromisoformat(m.group(1)) if m else None
    except ValueError:
        return None


def _issue(rule, severity, field, message):
    return {"rule": rule, "severity": severity, "field": field, "message": message}


def validate(inv: dict) -> list[dict]:
    issues = []
    for f in REQUIRED:
        if inv.get(f) in (None, ""):
            issues.append(_issue("missing_field", "error", f, f"{LABELS[f]} is missing."))

    nums = {}
    for f in ("subtotal", "tax", "total"):
        raw = inv.get(f)
        if raw in (None, ""):
            continue
        d = to_decimal(raw)
        if d is None:
            issues.append(_issue("invalid_number", "error", f, f"{LABELS[f]} isn't a number: {raw!r}."))
            continue
        if d < 0:
            issues.append(_issue("negative_amount", "warning", f, f"{LABELS[f]} is negative ({d})."))
        nums[f] = d

    if inv.get("invoice_date") not in (None, ""):
        d = parse_date(inv["invoice_date"])
        if d is None:
            issues.append(_issue("invalid_date", "error", "invoice_date", f"{inv['invoice_date']!r} isn't a valid date."))
        elif d > date.today():
            issues.append(_issue("future_date", "warning", "invoice_date", f"The invoice date {d} is in the future."))

    cur = inv.get("currency")
    if cur not in (None, "") and not re.fullmatch(r"[A-Z]{3}", str(cur).strip().upper()):
        issues.append(_issue("invalid_currency", "warning", "currency", f"{cur!r} isn't a currency code like USD or EUR."))

    amounts = []
    for n, li in enumerate(inv.get("line_items") or [], 1):
        qty, price, amt = (to_decimal(li.get(k)) for k in ("quantity", "unit_price", "amount"))
        if li.get("amount") not in (None, "") and amt is None:
            issues.append(_issue("invalid_number", "error", "line_items", f"Line {n}: the amount {li['amount']!r} isn't a number."))
        if qty is not None and price is not None and amt is not None and abs(qty * price - amt) > TOL:
            issues.append(_issue("line_item_math", "warning", "line_items", f"Line {n}: {qty:g} × {price:g} is {qty * price:.2f}, but the amount is {amt}."))
        if amt is not None:
            amounts.append(amt)

    if amounts:
        items_sum = sum(amounts)
        target = "subtotal" if "subtotal" in nums else ("total" if "total" in nums and "tax" not in nums else None)
        if target and abs(items_sum - nums[target]) > TOL * len(amounts):
            issues.append(_issue("line_items_mismatch", "error", target, f"Line items add up to {items_sum}, but the {target} is {nums[target]}."))

    if {"subtotal", "tax", "total"} <= nums.keys() and abs(nums["subtotal"] + nums["tax"] - nums["total"]) > TOL:
        issues.append(_issue("total_mismatch", "error", "total",
                             f"Subtotal plus tax is {nums['subtotal'] + nums['tax']}, but the total is {nums['total']}."))

    for f in inv.get("uncertain_fields") or []:
        issues.append(_issue("low_confidence", "warning", f, f"{LABELS.get(f, f)} may have been read wrong. Compare it with the source."))
    return issues


def needs_review(issues: list[dict]) -> bool:
    return any(i["severity"] == "error" or i["rule"] in ("low_confidence", "poor_scan") for i in issues)
