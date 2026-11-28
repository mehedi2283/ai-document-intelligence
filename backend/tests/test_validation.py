from datetime import date, timedelta
from decimal import Decimal

import pytest

from app.validation import needs_review, to_decimal, validate

GOOD = {
    "invoice_number": "INV-1", "invoice_date": "2024-03-01", "supplier_name": "Acme", "customer_name": "Bob",
    "subtotal": 100, "tax": 10, "total": 110, "currency": "USD",
    "line_items": [{"description": "A", "quantity": 2, "unit_price": 25, "amount": 50},
                   {"description": "B", "quantity": 1, "unit_price": 50, "amount": 50}],
    "uncertain_fields": [],
}


def rules(inv):
    return {i["rule"] for i in validate(inv)}


@pytest.mark.parametrize("raw,expected", [
    ("1,234.50", "1234.50"), ("$ 99", "99"), ("(12.00)", "-12.00"), ("1.234,56", "1234.56"),
    ("12,50", "12.50"), (12.5, "12.5"), ("abc", None), ("", None), (None, None), ("1.2.3", None),
])
def test_to_decimal(raw, expected):
    assert to_decimal(raw) == (Decimal(expected) if expected else None)


def test_clean_invoice_passes():
    issues = validate(GOOD)
    assert issues == []
    assert not needs_review(issues)


def test_missing_fields():
    r = validate({**GOOD, "invoice_number": None, "total": ""})
    assert {(i["rule"], i["field"]) for i in r} >= {("missing_field", "invoice_number"), ("missing_field", "total")}
    assert needs_review(r)


def test_total_mismatch():
    assert "total_mismatch" in rules({**GOOD, "total": 120})


def test_line_items_mismatch():
    assert "line_items_mismatch" in rules({**GOOD, "subtotal": 90, "total": 100})


def test_line_item_math():
    items = [{"quantity": 2, "unit_price": 25, "amount": 60}, {"amount": 40}]
    assert "line_item_math" in rules({**GOOD, "line_items": items})


def test_invalid_number_and_date():
    r = rules({**GOOD, "tax": "ten", "invoice_date": "31/31/2024"})
    assert {"invalid_number", "invalid_date"} <= r


def test_future_date_is_warning_only():
    r = validate({**GOOD, "invoice_date": (date.today() + timedelta(days=30)).isoformat()})
    assert [i["rule"] for i in r] == ["future_date"]
    assert not needs_review(r)


def test_low_confidence_flags_review():
    r = validate({**GOOD, "uncertain_fields": ["supplier_name"]})
    assert needs_review(r)


def test_rounding_tolerance():
    assert "total_mismatch" not in rules({**GOOD, "total": 110.01})
