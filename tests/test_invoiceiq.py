import logging
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker

import src.database as db_module
import src.invoice_processor as ip
from backend.main import app
from src.agent import ask_business_agent, build_agent_context, format_document
from src.models import collapse_whitespace


@pytest.fixture()
def temp_db(tmp_path, monkeypatch):
    """Isolate SQLite database per test without touching invoiceiq.db."""
    db_path = tmp_path / "test_invoiceiq.db"
    test_engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False},
    )

    @event.listens_for(test_engine, "connect")
    def _pragma(dbapi_connection, _record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON;")
        cursor.close()

    TestSessionLocal = sessionmaker(
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
        bind=test_engine,
    )

    monkeypatch.setattr(db_module, "DATABASE_PATH", db_path)
    monkeypatch.setattr(db_module, "DATABASE_URL", f"sqlite:///{db_path}")
    monkeypatch.setattr(db_module, "engine", test_engine)
    monkeypatch.setattr(db_module, "SessionLocal", TestSessionLocal)

    db_module.init_db()
    yield test_engine
    test_engine.dispose()


def _field(value=None, *, currency_amount=None, currency_code="INR", content=None, value_array=None, value_object=None):
    ns = SimpleNamespace(
        value_string=value if isinstance(value, str) else None,
        value_number=value if isinstance(value, (int, float)) and not isinstance(value, bool) else None,
        value_integer=None,
        value_date=None,
        value_time=None,
        value_currency=(
            SimpleNamespace(amount=currency_amount, currency_code=currency_code)
            if currency_amount is not None
            else None
        ),
        value_array=value_array,
        value_object=value_object,
        content=content,
    )
    return ns


# =========================================================
# ISSUE 1: NEWLINES IN PARTY NAMES
# =========================================================

def test_collapse_whitespace_helper():
    assert collapse_whitespace(None) is None
    assert collapse_whitespace("   \n\t  ") is None
    assert collapse_whitespace("NORTHSTAR\nBUSINESS\t  SYSTEMS") == "NORTHSTAR BUSINESS SYSTEMS"


def test_party_name_newlines_cleaned_on_extract_and_patch(temp_db):
    fields = {
        "InvoiceId": _field("INV-101"),
        "CustomerName": _field("NORTHSTAR\nBUSINESS   SYSTEMS"),
        "SubTotal": _field(currency_amount=1000.0),
        "InvoiceTotal": _field(currency_amount=1000.0),
    }
    doc = ip.extract_invoice_from_fields(fields, client_doc_type="SALES")
    assert doc.party_name == "NORTHSTAR BUSINESS SYSTEMS"

    saved, is_new = db_module.save_document(doc)
    assert is_new is True
    assert saved.party_name == "NORTHSTAR BUSINESS SYSTEMS"

    client = TestClient(app)
    resp = client.patch(
        f"/api/documents/{saved.id}",
        json={"party_name": "ACME\nCORP\tLTD"},
    )
    assert resp.status_code == 200
    assert resp.json()["document"]["party_name"] == "ACME CORP LTD"


def test_init_db_migration_cleans_existing_party_names_idempotently(temp_db):
    with temp_db.connect() as conn:
        conn.execute(
            text(
                "INSERT INTO documents (transaction_id, document_type, party_name) "
                "VALUES ('TX-RAW-1', 'SALES', 'NORTHSTAR\nBUSINESS   SYSTEMS');"
            )
        )
        conn.commit()

    # First migration cleans the embedded newline
    db_module.init_db()
    # Second run is idempotent
    db_module.init_db()

    docs = db_module.get_all_documents()
    assert len(docs) == 1
    assert docs[0].party_name == "NORTHSTAR BUSINESS SYSTEMS"


# =========================================================
# ISSUE 2: GST SPLIT (CGST / SGST / IGST)
# =========================================================

def test_gst_breakdown_extraction_api_analytics_agent_and_cascade_delete(temp_db, monkeypatch):
    sales_fields = {
        "InvoiceId": _field("SAL-001"),
        "CustomerName": _field("Alpha Traders"),
        "SubTotal": _field(currency_amount=1000.0),
        "TotalTax": _field(currency_amount=180.0),
        "InvoiceTotal": _field(currency_amount=1180.0),
        "TaxItems": _field(
            value_array=[
                _field(
                    value_object={
                        "Description": _field("CGST @ 9%"),
                        "Rate": _field(9.0),
                        "Amount": _field(currency_amount=90.0),
                    }
                ),
                _field(
                    value_object={
                        "Description": _field("SGST @ 9%"),
                        "Rate": _field(9.0),
                        "Amount": _field(currency_amount=90.0),
                    }
                ),
            ]
        ),
    }

    purchase_fields = {
        "InvoiceId": _field("PUR-001"),
        "VendorName": _field("Beta Logistics"),
        "SubTotal": _field(currency_amount=2000.0),
        "TotalTax": _field(currency_amount=360.0),
        "InvoiceTotal": _field(currency_amount=2360.0),
        "TaxItems": _field(
            value_array=[
                _field(
                    value_object={
                        "TaxType": _field("IGST"),
                        "Rate": _field(18.0),
                        "Amount": _field(currency_amount=360.0),
                    }
                ),
            ]
        ),
    }

    # Inferred tax case: no TotalTax/TaxItems, tax inferred from 550 - 500 = 50 -> empty breakdown
    inferred_fields = {
        "InvoiceId": _field("SAL-INF-002"),
        "CustomerName": _field("Gamma Corp"),
        "SubTotal": _field(currency_amount=500.0),
        "InvoiceTotal": _field(currency_amount=550.0),
    }

    sales_doc, _ = db_module.save_document(ip.extract_invoice_from_fields(sales_fields, "SALES"))
    purchase_doc, _ = db_module.save_document(ip.extract_invoice_from_fields(purchase_fields, "PURCHASE"))
    inferred_doc, _ = db_module.save_document(ip.extract_invoice_from_fields(inferred_fields, "SALES"))

    assert inferred_doc.is_tax_inferred is True
    assert inferred_doc.tax == 50.0
    assert inferred_doc.tax_breakdown == []

    client = TestClient(app)

    # GET /api/documents/{id} includes tax_breakdown
    detail_resp = client.get(f"/api/documents/{sales_doc.id}")
    assert detail_resp.status_code == 200
    detail_data = detail_resp.json()
    assert len(detail_data["tax_breakdown"]) == 2
    assert {(t["tax_type"], t["rate"], t["amount"]) for t in detail_data["tax_breakdown"]} == {
        ("CGST", 9.0, 90.0),
        ("SGST", 9.0, 90.0),
    }

    # GET /api/analytics/summary includes tax_breakdown split by sales vs purchases
    summary_resp = client.get("/api/analytics/summary")
    assert summary_resp.status_code == 200
    tb = summary_resp.json()["tax_breakdown"]
    assert tb["collected_on_sales"] == {"CGST": 90.0, "SGST": 90.0}
    assert tb["paid_on_purchases"] == {"IGST": 360.0}
    assert tb["total_by_type"] == {"CGST": 90.0, "IGST": 360.0, "SGST": 90.0}

    # Agent context & prompt include breakdown and instructions
    formatted_sales = format_document(db_module.get_document_by_id(sales_doc.id))
    assert len(formatted_sales["tax_breakdown"]) == 2
    ctx = build_agent_context([formatted_sales])
    assert ctx["summary"]["tax_breakdown"]["collected_on_sales"] == {"CGST": 90.0, "SGST": 90.0}

    mock_openai = MagicMock()
    mock_openai.responses.create.return_value = SimpleNamespace(output_text="CGST 90, SGST 90")
    answer = ask_business_agent("Give me GST breakdown", client=mock_openai)
    assert answer == "CGST 90, SGST 90"
    sent_instructions = mock_openai.responses.create.call_args.kwargs["instructions"]
    assert "CGST, SGST, and IGST" in sent_instructions

    # Cascade delete removes document_taxes rows
    del_resp = client.delete(f"/api/documents/{sales_doc.id}")
    assert del_resp.status_code == 200
    with temp_db.connect() as conn:
        remaining = conn.execute(
            text("SELECT COUNT(*) FROM document_taxes WHERE document_id = :id"),
            {"id": sales_doc.id},
        ).scalar()
    assert remaining == 0


# =========================================================
# ISSUE 3: PAYMENT STATUS EXTRACTION & PATCH
# =========================================================

@pytest.mark.parametrize(
    "ocr_text,expected",
    [
        ("Invoice #1\nPayment Status: Unpaid\nTotal: 500", "UNPAID"),
        ("Invoice #2\nPayment Status: Paid\nTotal: 500", "PAID"),
        ("Invoice #3\nStatus: Partially Paid\nBalance: 200", "PARTIAL"),
        ("Invoice #4\nPayment Status: Pending", "UNPAID"),
        ("Invoice #5\nPayment Status: Overdue", "OVERDUE"),
        ("INVOICE\nPAID\nThank you for your business", "PAID"),
        ("Total: 1000\nAmount Due: 0.00", "PAID"),
        ("Invoice Date: 01 Jan 2020\nDue Date: 15 Jan 2020\nPayment Terms: Net 30", None),
    ],
)
def test_payment_status_detection_from_ocr_text(ocr_text, expected):
    fields = {
        "InvoiceId": _field("INV-PS"),
        "DueDate": _field("2020-01-15"),
        "PaymentTerms": _field("Net 30"),
    }
    doc = ip.extract_invoice_from_fields(fields, client_doc_type="SALES", raw_text=ocr_text)
    assert doc.payment_status == expected


def test_payment_status_patch_and_agent_unknown_instruction(temp_db):
    fields = {
        "InvoiceId": _field("INV-PS-2"),
        "CustomerName": _field("Delta Inc"),
    }
    saved, _ = db_module.save_document(ip.extract_invoice_from_fields(fields, "SALES", raw_text="No status"))
    assert saved.payment_status is None

    client = TestClient(app)
    ok_resp = client.patch(f"/api/documents/{saved.id}", json={"payment_status": "OVERDUE"})
    assert ok_resp.status_code == 200
    assert ok_resp.json()["document"]["payment_status"] == "OVERDUE"

    bad_resp = client.patch(f"/api/documents/{saved.id}", json={"payment_status": "BOGUS"})
    assert bad_resp.status_code == 422

    # UNKNOWN stored value is preserved in format_document and agent prompt handles it
    client.patch(f"/api/documents/{saved.id}", json={"payment_status": "UNKNOWN"})
    formatted = format_document(db_module.get_document_by_id(saved.id))
    assert formatted["payment_status"] == "UNKNOWN"

    mock_openai = MagicMock()
    mock_openai.responses.create.return_value = SimpleNamespace(output_text="not stated on the invoice")
    ask_business_agent("What is the payment status?", document_id=saved.id, client=mock_openai)
    sent_instructions = mock_openai.responses.create.call_args.kwargs["instructions"]
    assert "not stated on the invoice" in sent_instructions


# =========================================================
# ISSUE 4: DEBUG LOGGING FOR PARTY NAME ROUTING
# =========================================================

def test_party_name_debug_logging_records_candidates_and_choice(caplog):
    fields = {
        "CustomerName": _field("Buyer Co"),
        "VendorName": _field("Seller Co"),
        "BillingAddressRecipient": _field("Billing Co"),
    }
    with caplog.at_level(logging.DEBUG, logger="src.invoice_processor"):
        sales_party = ip.extract_party_name(fields, document_type="SALES")
        purchase_party = ip.extract_party_name(fields, document_type="PURCHASE")

    assert sales_party == "Buyer Co"
    assert purchase_party == "Seller Co"
    assert "CustomerName" in caplog.text
    assert "VendorName" in caplog.text
    assert "BillingAddressRecipient" in caplog.text
    assert "from_field=CustomerName" in caplog.text
    assert "from_field=VendorName" in caplog.text


# =========================================================
# MOCKED AZURE CLIENT END-TO-END EXTRACTION TEST
# =========================================================

def test_extract_invoice_with_mocked_azure_client(tmp_path, monkeypatch):
    dummy_pdf = tmp_path / "dummy.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.4\n%mock")

    mock_result = SimpleNamespace(
        content="TAX INVOICE\nPayment Status: Paid\nCGST 9% 45.00\nSGST 9% 45.00",
        documents=[
            SimpleNamespace(
                fields={
                    "InvoiceId": _field("AZ-999"),
                    "CustomerName": _field("ORION\nTECH"),
                    "SubTotal": _field(currency_amount=500.0),
                    "TotalTax": _field(currency_amount=90.0),
                    "InvoiceTotal": _field(currency_amount=590.0),
                    "TaxItems": _field(
                        value_array=[
                            _field(value_object={"Description": _field("CGST 9%"), "Amount": _field(currency_amount=45.0)}),
                            _field(value_object={"Description": _field("SGST 9%"), "Amount": _field(currency_amount=45.0)}),
                        ]
                    ),
                }
            )
        ],
    )
    mock_poller = MagicMock()
    mock_poller.result.return_value = mock_result
    mock_client = MagicMock()
    mock_client.begin_analyze_document.return_value = mock_poller
    monkeypatch.setattr(ip, "get_document_client", lambda: mock_client)

    doc = ip.extract_invoice(str(dummy_pdf), document_type="SALES")
    assert doc.party_name == "ORION TECH"
    assert doc.payment_status == "PAID"
    assert doc.tax == 90.0
    assert [(t.tax_type, t.rate, t.amount) for t in doc.tax_breakdown] == [
        ("CGST", 9.0, 45.0),
        ("SGST", 9.0, 45.0),
    ]


# =========================================================
# TAXDETAILS, OCR TEXT FALLBACK, MISMATCH & RE-UPLOAD TESTS
# =========================================================

def test_inv_s_1001_and_pur_2026_0457_ocr_fallback_db_api_agent_and_reupload(temp_db):
    inv_s_1001_ocr = (
        "TAX INVOICE\n"
        "Invoice No: INV-S-1001\n"
        "Subtotal: 51,000.00\n"
        "CGST @ 9%  4,590.00\n"
        "SGST 9%: 4,590.00\n"
        "Total Tax: 9,180.00\n"
        "Grand Total: 60,180.00\n"
    )
    inv_s_fields = {
        "InvoiceId": _field("INV-S-1001"),
        "CustomerName": _field("Northstar Business Systems"),
        "SubTotal": _field(currency_amount=51000.0),
        "TotalTax": _field(currency_amount=9180.0),
        "InvoiceTotal": _field(currency_amount=60180.0),
    }

    pur_0457_ocr = (
        "PURCHASE INVOICE\n"
        "Invoice No: PUR-2026-0457\n"
        "Subtotal: 124,000.00\n"
        "IGST @ 18%  22,320.00\n"
        "Total Tax: 22,320.00\n"
        "Total: 146,320.00\n"
    )
    pur_fields = {
        "InvoiceId": _field("PUR-2026-0457"),
        "VendorName": _field("Apex Industrial"),
        "SubTotal": _field(currency_amount=124000.0),
        "TotalTax": _field(currency_amount=22320.0),
        "InvoiceTotal": _field(currency_amount=146320.0),
    }

    doc_sales = ip.extract_invoice_from_fields(inv_s_fields, "SALES", raw_text=inv_s_1001_ocr)
    assert doc_sales.tax == 9180.0
    assert doc_sales.breakdown_mismatch is False
    assert [(t.tax_type, t.rate, t.amount) for t in doc_sales.tax_breakdown] == [
        ("CGST", 9.0, 4590.0),
        ("SGST", 9.0, 4590.0),
    ]

    doc_purchase = ip.extract_invoice_from_fields(pur_fields, "PURCHASE", raw_text=pur_0457_ocr)
    assert doc_purchase.tax == 22320.0
    assert doc_purchase.breakdown_mismatch is False
    assert [(t.tax_type, t.rate, t.amount) for t in doc_purchase.tax_breakdown] == [
        ("IGST", 18.0, 22320.0),
    ]

    saved_sales, is_new_1 = db_module.save_document(doc_sales)
    saved_purchase, is_new_2 = db_module.save_document(doc_purchase)
    assert is_new_1 is True and is_new_2 is True

    # Re-upload INV-S-1001: must replace old rows, not duplicate them
    reloaded_sales, is_new_reupload = db_module.save_document(doc_sales, update_existing=True)
    assert is_new_reupload is False
    assert len(reloaded_sales.tax_breakdown) == 2

    client = TestClient(app)
    detail = client.get(f"/api/documents/{saved_sales.id}").json()
    assert detail["breakdown_mismatch"] is False
    assert [(t["tax_type"], t["rate"], t["amount"]) for t in detail["tax_breakdown"]] == [
        ("CGST", 9.0, 4590.0),
        ("SGST", 9.0, 4590.0),
    ]

    summary = client.get("/api/analytics/summary").json()
    assert summary["tax_breakdown"]["collected_on_sales"] == {"CGST": 4590.0, "SGST": 4590.0}
    assert summary["tax_breakdown"]["paid_on_purchases"] == {"IGST": 22320.0}
    assert summary["tax_breakdown"]["total_by_type"] == {"CGST": 4590.0, "IGST": 22320.0, "SGST": 4590.0}

    ctx = build_agent_context([
        format_document(db_module.get_document_by_id(saved_sales.id)),
        format_document(db_module.get_document_by_id(saved_purchase.id)),
    ])
    assert ctx["summary"]["tax_breakdown"]["collected_on_sales"] == {"CGST": 4590.0, "SGST": 4590.0}
    assert ctx["summary"]["tax_breakdown"]["paid_on_purchases"] == {"IGST": 22320.0}


def test_tax_details_without_type_labels_uses_ocr_fallback_or_preserves_untyped(caplog):
    # Case A: Azure returns TaxDetails without type labels, OCR text has typed lines -> uses OCR fallback
    fields_untyped = {
        "InvoiceId": _field("INV-UNTYPED-1"),
        "SubTotal": _field(currency_amount=51000.0),
        "TotalTax": _field(currency_amount=9180.0),
        "InvoiceTotal": _field(currency_amount=60180.0),
        "TaxDetails": _field(
            value_array=[
                _field(value_object={"Rate": _field(9.0), "Amount": _field(currency_amount=4590.0)}),
                _field(value_object={"Rate": _field(9.0), "Amount": _field(currency_amount=4590.0)}),
            ]
        ),
    }
    with caplog.at_level(logging.DEBUG, logger="src.invoice_processor"):
        doc_with_text = ip.extract_invoice_from_fields(
            fields_untyped,
            "SALES",
            raw_text="CGST @ 9%  4,590.00\nSGST 9%: 4,590.00",
        )
    assert [(t.tax_type, t.rate, t.amount) for t in doc_with_text.tax_breakdown] == [
        ("CGST", 9.0, 4590.0),
        ("SGST", 9.0, 4590.0),
    ]
    assert "TaxDetails=" in caplog.text
    assert "TaxItems=" in caplog.text
    assert "TotalTax=" in caplog.text

    # Case B: Azure returns TaxDetails without type labels and OCR text has no typed lines -> keeps OTHER
    doc_no_text = ip.extract_invoice_from_fields(fields_untyped, "SALES", raw_text="No typed tax lines")
    assert [(t.tax_type, t.rate, t.amount) for t in doc_no_text.tax_breakdown] == [
        ("OTHER", 9.0, 4590.0),
        ("OTHER", 9.0, 4590.0),
    ]


def test_tax_breakdown_mismatch_sets_flag_and_warns_without_altering_tax(temp_db, caplog):
    fields = {
        "InvoiceId": _field("INV-MISMATCH"),
        "CustomerName": _field("Mismatch Corp"),
        "SubTotal": _field(currency_amount=1000.0),
        "TotalTax": _field(currency_amount=200.0),
        "InvoiceTotal": _field(currency_amount=1200.0),
        "TaxDetails": _field(
            value_array=[
                _field(value_object={"Description": _field("CGST 9%"), "Rate": _field(9.0), "Amount": _field(currency_amount=90.0)}),
                _field(value_object={"Description": _field("SGST 9%"), "Rate": _field(9.0), "Amount": _field(currency_amount=90.0)}),
            ]
        ),
    }
    with caplog.at_level(logging.WARNING, logger="src.invoice_processor"):
        doc = ip.extract_invoice_from_fields(fields, "SALES")

    assert doc.tax == 200.0
    assert doc.breakdown_mismatch is True
    assert len(doc.tax_breakdown) == 2
    assert "does not match extracted total tax" in caplog.text

    saved, _ = db_module.save_document(doc)
    assert saved.breakdown_mismatch is True
    assert saved.tax == 200.0


# =========================================================
# SESSION ISOLATION & CLEAR SESSION DOCUMENTS
# =========================================================

def test_session_isolation_and_clear_session_documents(temp_db):
    fields_a = {
        "InvoiceId": _field("INV-SHARED-1"),
        "CustomerName": _field("Session A Customer"),
        "SubTotal": _field(currency_amount=1000.0),
        "TotalTax": _field(currency_amount=180.0),
        "InvoiceTotal": _field(currency_amount=1180.0),
    }
    fields_b = {
        "InvoiceId": _field("INV-SHARED-1"),
        "CustomerName": _field("Session B Customer"),
        "SubTotal": _field(currency_amount=5000.0),
        "TotalTax": _field(currency_amount=900.0),
        "InvoiceTotal": _field(currency_amount=5900.0),
    }

    doc_a, is_new_a = db_module.save_document(
        ip.extract_invoice_from_fields(fields_a, "SALES"),
        session_id="session-a",
    )
    doc_b, is_new_b = db_module.save_document(
        ip.extract_invoice_from_fields(fields_b, "SALES"),
        session_id="session-b",
    )
    assert is_new_a is True and is_new_b is True
    assert doc_a.id != doc_b.id

    client = TestClient(app)

    # List & analytics are isolated per X-Session-Id
    list_a = client.get("/api/documents", headers={"X-Session-Id": "session-a"}).json()
    list_b = client.get("/api/documents", headers={"X-Session-Id": "session-b"}).json()
    assert list_a["total"] == 1
    assert list_a["documents"][0]["party_name"] == "Session A Customer"
    assert list_b["total"] == 1
    assert list_b["documents"][0]["party_name"] == "Session B Customer"

    summary_a = client.get("/api/analytics/summary", headers={"X-Session-Id": "session-a"}).json()
    summary_b = client.get("/api/analytics/summary", headers={"X-Session-Id": "session-b"}).json()
    assert summary_a["revenue"] == 1180.0
    assert summary_b["revenue"] == 5900.0

    # Cross-session access returns 404
    assert client.get(f"/api/documents/{doc_b.id}", headers={"X-Session-Id": "session-a"}).status_code == 404
    assert client.patch(
        f"/api/documents/{doc_b.id}",
        headers={"X-Session-Id": "session-a"},
        json={"payment_status": "PAID"},
    ).status_code == 404

    # DELETE /api/documents requires X-Session-Id and clears only that session
    assert client.delete("/api/documents").status_code == 400
    clear_a = client.delete("/api/documents", headers={"X-Session-Id": "session-a"})
    assert clear_a.status_code == 200
    assert clear_a.json()["deleted_count"] == 1

    assert client.get("/api/documents", headers={"X-Session-Id": "session-a"}).json()["total"] == 0
    assert client.get("/api/documents", headers={"X-Session-Id": "session-b"}).json()["total"] == 1
