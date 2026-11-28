from types import SimpleNamespace

import pytest

from app import llm

SAMPLE = """ACME SUPPLIES LTD
12 High Street, London
INVOICE
Invoice No: INV-2024-0042
Invoice Date: 2024-03-15
Bill To: Globex Corporation
Widget x2   50.00
Subtotal: £100.00
VAT (20%): £20.00
Total Due: £120.00
"""


def test_regex_baseline():
    out = llm.regex_extract(SAMPLE)
    assert out["invoice_number"] == "INV-2024-0042"
    assert out["invoice_date"] == "2024-03-15"
    assert out["customer_name"] == "Globex Corporation"
    assert (out["subtotal"], out["tax"], out["total"]) == (100.0, 20.0, 120.0)
    assert out["currency"] == "GBP"
    assert out["supplier_name"] == "ACME SUPPLIES LTD" and "supplier_name" in out["uncertain_fields"]


def test_regex_returns_none_instead_of_guessing():
    out = llm.regex_extract("Thank you for your business.")
    assert out["invoice_number"] is None and out["total"] is None and out["invoice_date"] is None


def test_empty_text_skips_llm():
    data, method = llm.extract_invoice("   ", provider="anthropic")
    assert method == "empty" and data["total"] is None


def _fake_client(parsed, stop_reason="end_turn"):
    calls = []

    def parse(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(stop_reason=stop_reason, parsed_output=parsed)

    return SimpleNamespace(messages=SimpleNamespace(parse=parse)), calls


def test_llm_path_uses_schema(monkeypatch):
    parsed = llm.InvoiceExtraction(invoice_number="INV-2024-0042", invoice_date="2024-03-15", supplier_name="Acme",
                                   customer_name=None, subtotal=100, tax=20, total=120, currency="GBP",
                                   line_items=[], uncertain_fields=[])
    client, calls = _fake_client(parsed)
    monkeypatch.setattr(llm, "_client", lambda: client)
    data, method = llm.extract_invoice(SAMPLE, provider="anthropic")
    assert method == "anthropic" and data["total"] == 120 and data["customer_name"] is None
    assert calls[0]["output_format"] is llm.InvoiceExtraction
    assert "<document>" in calls[0]["messages"][0]["content"]


def test_llm_refusal_raises(monkeypatch):
    client, _ = _fake_client(None, stop_reason="refusal")
    monkeypatch.setattr(llm, "_client", lambda: client)
    with pytest.raises(llm.LLMError):
        llm.extract_invoice(SAMPLE, provider="anthropic")


def _fake_openai(parsed, refusal=None):
    calls = []

    def parse(**kwargs):
        calls.append(kwargs)
        msg = SimpleNamespace(parsed=parsed, refusal=refusal)
        return SimpleNamespace(choices=[SimpleNamespace(message=msg, finish_reason="stop")])

    return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(parse=parse))), calls


def test_openai_path_uses_schema(monkeypatch):
    parsed = llm.InvoiceExtraction(invoice_number="INV-2024-0042", invoice_date=None, supplier_name="Acme",
                                   customer_name="Globex", subtotal=100, tax=20, total=120, currency="GBP",
                                   line_items=[], uncertain_fields=["supplier_name"])
    client, calls = _fake_openai(parsed)
    monkeypatch.setattr(llm, "_openai_client", lambda: client)
    data, method = llm.extract_invoice(SAMPLE, provider="openai")
    assert method == "openai" and data["invoice_date"] is None and data["uncertain_fields"] == ["supplier_name"]
    assert calls[0]["response_format"] is llm.InvoiceExtraction
    assert calls[0]["messages"][0] == {"role": "system", "content": llm.SYSTEM_PROMPT}
    assert "<document>" in calls[0]["messages"][1]["content"]


def test_openai_refusal_raises(monkeypatch):
    client, _ = _fake_openai(None, refusal="I can't help with that.")
    monkeypatch.setattr(llm, "_openai_client", lambda: client)
    with pytest.raises(llm.LLMError):
        llm.extract_invoice(SAMPLE, provider="openai")


def test_schema_is_valid_for_openai_strict_mode():
    """OpenAI strict mode needs every property listed as required; nullable fields must not have defaults."""
    from openai.lib._pydantic import to_strict_json_schema

    schema = to_strict_json_schema(llm.InvoiceExtraction)
    assert set(schema["required"]) == set(schema["properties"])
    assert schema["additionalProperties"] is False
