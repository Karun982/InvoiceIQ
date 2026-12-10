from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from backend.main import app
from src.models import BusinessDocument, InvoiceItem


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client


def test_api_health(client):
    res = client.get("/api/health")
    assert res.status_code == 200
    assert res.json() == {"status": "healthy", "service": "InvoiceIQ"}


def test_api_ui_static_mount_serves_index(client):
    res = client.get("/ui/index.html")
    assert res.status_code == 200
    assert "InvoiceIQ" in res.text


def test_api_documents_list(client, seeded_sample_docs):
    res = client.get("/api/documents")
    assert res.status_code == 200
    data = res.json()
    assert data["success"] is True
    assert data["total"] == 2
    assert isinstance(data["documents"], list)
    assert len(data["documents"]) == 2


def test_api_documents_pagination(client, seeded_sample_docs):
    res = client.get("/api/documents?limit=1&offset=1")
    assert res.status_code == 200
    data = res.json()
    assert data["total"] == 2
    assert data["limit"] == 1
    assert data["offset"] == 1
    assert len(data["documents"]) == 1


def test_api_single_document(client, seeded_sample_docs):
    res_list = client.get("/api/documents")
    docs = res_list.json()["documents"]
    doc_id = docs[0]["id"]

    res_single = client.get(f"/api/documents/{doc_id}")
    assert res_single.status_code == 200
    data = res_single.json()
    assert data["id"] == doc_id
    assert "items" in data
    assert isinstance(data["items"], list)


def test_api_analytics_summary(client, seeded_sample_docs):
    res = client.get("/api/analytics/summary")
    assert res.status_code == 200
    data = res.json()
    assert data["success"] is True
    assert data["revenue"] == 153400.0
    assert data["purchases"] == 336300.0
    assert data["net_balance"] == -182900.0
    assert data["sales_tax"] == 23400.0
    assert data["purchase_tax"] == 51300.0
    assert data["total_tax"] == 74700.0
    assert data["net_tax"] == -27900.0


def test_api_chat_endpoint_mocked(client):
    with patch("backend.main.ask_business_agent") as mock_ask:
        mock_ask.return_value = "Total sales are ₹1,53,400 with ₹23,400 in GST collected."

        res = client.post("/api/chat", json={"message": "What is my total sales?"})
        assert res.status_code == 200
        assert res.json()["success"] is True
        assert "₹1,53,400" in res.json()["answer"]


def test_api_upload_document_mocked(client):
    mock_doc = BusinessDocument(
        transaction_id="INV-API-TEST-99",
        document_type="SALES",
        party_name="API TEST CLIENT",
        transaction_date="14 November 2026",
        due_date="29 November 2026",
        subtotal=50000.0,
        tax=9000.0,
        is_tax_inferred=False,
        total_amount=59000.0,
        items=[
            InvoiceItem(description="Test Cloud Server", quantity=1, unit_price=50000, amount=50000)
        ],
    )

    with patch("backend.main.extract_invoice", return_value=mock_doc) as mock_extract:
        dummy_file = ("test_invoice.pdf", b"%PDF-1.4 mock pdf content", "application/pdf")
        res = client.post(
            "/api/documents/upload",
            files={"file": dummy_file},
            data={"document_type": "SALES"},
        )
        assert res.status_code == 200
        mock_extract.assert_called_once()
        assert mock_extract.call_args.kwargs.get("document_type") == "SALES"
        data = res.json()
        assert data["success"] is True
        assert data["document"]["transaction_id"] == "INV-API-TEST-99"
        assert data["document"]["total_amount"] == 59000.0


def test_api_upload_auto_classifies_when_document_type_omitted(client):
    mock_doc = BusinessDocument(
        transaction_id="EXP-AUTO-01",
        document_type="OTHER",
        party_name="City Power",
        total_amount=2400.0,
        items=[],
    )

    with patch("backend.main.extract_invoice", return_value=mock_doc), \
         patch("backend.main.classify_document", return_value="EXPENSE") as mock_classify:
        res = client.post(
            "/api/documents/upload",
            files={"file": ("bill.pdf", b"%PDF-1.4 bill", "application/pdf")},
        )
        assert res.status_code == 200
        mock_classify.assert_called_once()
        assert res.json()["document"]["document_type"] == "EXPENSE"


def test_api_upload_validation_rejects_empty_and_mismatched_magic_bytes(client):
    res_empty = client.post(
        "/api/documents/upload",
        files={"file": ("empty.pdf", b"", "application/pdf")},
        data={"document_type": "SALES"},
    )
    assert res_empty.status_code == 400

    res_spoofed = client.post(
        "/api/documents/upload",
        files={"file": ("fake.pdf", b"not actually a pdf", "application/pdf")},
        data={"document_type": "SALES"},
    )
    assert res_spoofed.status_code == 400

    res_ext = client.post(
        "/api/documents/upload",
        files={"file": ("notes.txt", b"hello", "text/plain")},
        data={"document_type": "SALES"},
    )
    assert res_ext.status_code == 400


def test_api_upload_rejects_oversized_and_handles_value_error_422(client, monkeypatch):
    import backend.main as main_mod

    monkeypatch.setattr(main_mod, "MAX_UPLOAD_BYTES", 32)
    res_big = client.post(
        "/api/documents/upload",
        files={"file": ("big.pdf", b"%PDF-" + b"x" * 100, "application/pdf")},
        data={"document_type": "SALES"},
    )
    assert res_big.status_code == 413

    with patch("backend.main.extract_invoice", side_effect=ValueError("No invoice detected")):
        res_unproc = client.post(
            "/api/documents/upload",
            files={"file": ("blank.pdf", b"%PDF-1.4", "application/pdf")},
            data={"document_type": "SALES"},
        )
        assert res_unproc.status_code == 422


def test_api_chat_missing_document_id_and_patch_empty_body(client):
    res_chat = client.post("/api/chat", json={"message": "Total?", "document_id": 999999})
    assert res_chat.status_code == 404

    res_patch = client.patch("/api/documents/1", json={})
    assert res_patch.status_code == 400


def test_api_document_patch_and_delete_lifecycle(client):
    mock_doc = BusinessDocument(
        transaction_id="INV-CRUD-TEST-01",
        document_type="SALES",
        party_name="CRUD INITIAL",
        subtotal=1000.0,
        tax=180.0,
        total_amount=1180.0,
        items=[InvoiceItem(description="Service", quantity=1, unit_price=1000, amount=1000)],
    )

    with patch("backend.main.extract_invoice", return_value=mock_doc):
        res_upload = client.post(
            "/api/documents/upload",
            files={"file": ("crud.pdf", b"%PDF-1.4 content", "application/pdf")},
            data={"document_type": "SALES"},
        )
        assert res_upload.status_code == 200
        doc_id = res_upload.json()["document"]["id"]

    res_patch = client.patch(
        f"/api/documents/{doc_id}",
        json={"document_type": "EXPENSE", "party_name": "CRUD UPDATED"},
    )
    assert res_patch.status_code == 200
    assert res_patch.json()["document"]["document_type"] == "EXPENSE"
    assert res_patch.json()["document"]["party_name"] == "CRUD UPDATED"

    res_del = client.delete(f"/api/documents/{doc_id}")
    assert res_del.status_code == 200
    assert res_del.json()["success"] is True

    res_missing = client.get(f"/api/documents/{doc_id}")
    assert res_missing.status_code == 404


def test_api_reset_clears_database_and_analytics(client, seeded_sample_docs):
    res_reset = client.post("/api/reset")
    assert res_reset.status_code == 200
    assert res_reset.json()["success"] is True

    res_docs = client.get("/api/documents")
    assert res_docs.status_code == 200
    assert res_docs.json()["total"] == 0
    assert res_docs.json()["documents"] == []

    res_summary = client.get("/api/analytics/summary")
    assert res_summary.status_code == 200
    assert res_summary.json()["document_count"] == 0
    assert res_summary.json()["revenue"] == 0.0


def test_api_admin_key_protects_reset_when_configured(client, monkeypatch, seeded_sample_docs):
    monkeypatch.setenv("ADMIN_API_KEY", "super-secret-admin-key")

    res_unauth = client.post("/api/reset")
    assert res_unauth.status_code == 401

    res_auth = client.post(
        "/api/reset",
        headers={"X-API-Key": "super-secret-admin-key"},
    )
    assert res_auth.status_code == 200
    assert client.get("/api/documents").json()["total"] == 0


def test_api_chat_rejects_blank_message_and_forwards_history(client):
    res_blank = client.post("/api/chat", json={"message": "   "})
    assert res_blank.status_code == 400

    with patch("backend.main.ask_business_agent", return_value="Follow-up answer") as mock_ask:
        res = client.post(
            "/api/chat",
            json={
                "message": "And what was the tax?",
                "history": [
                    {"role": "user", "content": "Show my sales"},
                    {"role": "assistant", "content": "Sales are 153400."},
                ],
            },
        )
        assert res.status_code == 200
        assert res.json()["answer"] == "Follow-up answer"
        mock_ask.assert_called_once()
        assert len(mock_ask.call_args.kwargs["history"]) == 2
