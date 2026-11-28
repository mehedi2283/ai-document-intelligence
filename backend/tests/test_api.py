"""End-to-end API tests. Need PostgreSQL (run inside docker compose: `docker compose run --rm api pytest`)."""
import io
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, text

from app import llm, main, pipeline, worker
from app.db import SessionLocal, engine, init_db
from app.models import Document


def _pg_up() -> bool:
    try:
        with engine.connect() as c:
            c.execute(text("SELECT 1"))
        return True
    except Exception:
        return False


pytestmark = pytest.mark.skipif(not _pg_up(), reason="PostgreSQL not reachable")


@pytest.fixture()
def client(monkeypatch, tmp_path):
    init_db()
    monkeypatch.setattr(main.settings, "upload_dir", str(tmp_path))
    monkeypatch.setattr(main.settings, "api_key", "")
    # run the real Celery task synchronously, with the offline extractor and a fake embedder
    monkeypatch.setattr(main.process_document, "delay", lambda doc_id: worker.process_document.apply(args=[doc_id]))
    monkeypatch.setattr(pipeline, "extract_invoice", lambda t: llm.extract_invoice(t, provider="none"))
    monkeypatch.setattr(pipeline, "embed", lambda texts: [[0.1] * 384 for _ in texts])
    monkeypatch.setattr(main, "embed", lambda texts: [[0.1] * 384 for _ in texts])
    created = []
    with TestClient(main.app) as c:
        c.created = created
        yield c
    with SessionLocal() as s:
        s.execute(delete(Document).where(Document.id.in_(created)))
        s.commit()


def upload(c, name, content):
    r = c.post("/documents", files=[("files", (name, io.BytesIO(content)))])
    assert r.status_code == 201
    body = r.json()[0]
    if "id" in body:
        c.created.append(body["id"])
    return body


def csv_bytes(no, total="110.00"):
    return (f"Invoice No,Date,Supplier,Customer,Description,Amount,Subtotal,Tax,Total,Currency\n"
            f"{no},2024-03-01,Acme,Globex,Widget,100.00,100.00,10.00,{total},USD\n").encode()


def test_csv_upload_processes_and_validates(client):
    no = f"T-{uuid.uuid4().hex[:8]}"
    doc = upload(client, "ok.csv", csv_bytes(no))
    d = client.get(f"/documents/{doc['id']}").json()
    assert d["status"] == "done" and d["progress"] == 100 and d["invoice_count"] == 1
    assert {e["stage"] for e in d["events"]} >= {"extract_text", "ai_extract", "validate", "embed"}
    inv = client.get(f"/documents/{doc['id']}/invoices").json()[0]
    assert inv["invoice_number"] == no and inv["total"] == 110.0 and inv["issues"] == []


def test_math_error_flags_review_and_correction_clears_it(client):
    doc = upload(client, "bad.csv", csv_bytes(f"T-{uuid.uuid4().hex[:8]}", total="999.00"))
    assert client.get(f"/documents/{doc['id']}").json()["status"] == "needs_review"
    inv = client.get(f"/documents/{doc['id']}/invoices").json()[0]
    assert "total_mismatch" in {i["rule"] for i in inv["issues"]}

    assert client.patch(f"/invoices/{inv['id']}", json={"total": "abc"}).status_code == 422
    fixed = client.patch(f"/invoices/{inv['id']}", json={"total": "110.00"}).json()
    assert fixed["needs_review"] is False and fixed["issues"] == []
    assert fixed["corrections"][0]["old_value"] == "999.00"
    assert client.get(f"/documents/{doc['id']}").json()["status"] == "done"


def test_duplicate_invoice_detected(client):
    no = f"T-{uuid.uuid4().hex[:8]}"
    upload(client, "a.csv", csv_bytes(no))
    doc2 = upload(client, "b.csv", csv_bytes(no))
    inv = client.get(f"/documents/{doc2['id']}/invoices").json()[0]
    assert "duplicate_invoice" in {i["rule"] for i in inv["issues"]}
    cv = client.get(f"/invoices/{inv['id']}/crossverify").json()
    assert cv["matches"] and cv["matches"][0]["consistent"]


def test_rejects_unknown_file_type(client):
    body = upload(client, "evil.pdf", b"MZ\x90\x00 not a pdf")
    assert "error" in body and "id" not in body


def test_corrupted_pdf_fails_and_can_be_reprocessed(client):
    doc = upload(client, "broken.pdf", b"%PDF-1.4\n garbage")
    d = client.get(f"/documents/{doc['id']}").json()
    assert d["status"] == "failed" and d["error"]
    assert d["events"][-1]["status"] == "failed"
    r = client.post(f"/documents/{doc['id']}/reprocess")
    assert r.status_code == 202
    assert client.get(f"/documents/{doc['id']}").json()["status"] == "failed"  # still broken, but retried


def test_keyword_search(client):
    no = f"T-{uuid.uuid4().hex[:8]}"
    upload(client, "s.csv", csv_bytes(no))
    hits = client.get("/search", params={"q": no}).json()
    assert [h["invoice_number"] for h in hits] == [no]
    assert client.get("/search", params={"q": no, "min_total": 1000}).json() == []
    sem = client.get("/search", params={"q": "widgets from acme", "mode": "semantic"}).json()
    assert sem and sem[0]["score"] is not None


def test_api_key_required_when_configured(client, monkeypatch):
    monkeypatch.setattr(main.settings, "api_key", "secret")
    assert client.get("/documents").status_code == 401
    assert client.get("/documents", headers={"X-API-Key": "secret"}).status_code == 200


def test_delete_document_removes_data_and_file(client, tmp_path):
    doc = upload(client, "del.csv", csv_bytes(f"T-{uuid.uuid4().hex[:8]}"))
    stored = list(tmp_path.iterdir())
    assert len(stored) == 1
    assert client.delete(f"/documents/{doc['id']}").status_code == 204
    assert client.get(f"/documents/{doc['id']}").status_code == 404
    assert not stored[0].exists()
    assert client.delete(f"/documents/{doc['id']}").status_code == 404


def test_missing_document_404(client):
    assert client.get("/documents/999999999").status_code == 404
