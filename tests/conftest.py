import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

import src.database as database_module
from src.models import BusinessDocument, InvoiceItem


@pytest.fixture(autouse=True)
def isolated_test_db(tmp_path, monkeypatch):
    """Isolate every test from the workspace invoiceiq.db using a fresh temp SQLite DB."""
    db_file = tmp_path / "test_invoiceiq.db"
    db_url = f"sqlite:///{db_file}"

    test_engine = create_engine(
        db_url,
        connect_args={"check_same_thread": False},
    )

    @event.listens_for(test_engine, "connect")
    def _set_sqlite_pragma(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON;")
        cursor.close()

    TestingSessionLocal = sessionmaker(
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
        bind=test_engine,
    )

    monkeypatch.setattr(database_module, "DATABASE_PATH", db_file)
    monkeypatch.setattr(database_module, "DATABASE_URL", db_url)
    monkeypatch.setattr(database_module, "engine", test_engine)
    monkeypatch.setattr(database_module, "SessionLocal", TestingSessionLocal)

    database_module.init_db()
    try:
        yield test_engine
    finally:
        test_engine.dispose()


@pytest.fixture
def seeded_sample_docs():
    """Seed standard sales and purchase invoices into the isolated test database."""
    sales_doc = BusinessDocument(
        transaction_id="INV-2026-1045",
        document_type="SALES",
        party_name="TECHNOVA SOLUTIONS",
        transaction_date="14 November 2026",
        due_date="29 November 2026",
        subtotal=130000.0,
        tax=23400.0,
        is_tax_inferred=False,
        total_amount=153400.0,
        currency="INR",
        items=[
            InvoiceItem(
                description="Business laptop workstation",
                quantity=2.0,
                unit_price=50000.0,
                amount=100000.0,
            ),
            InvoiceItem(
                description="Network security appliance",
                quantity=1.0,
                unit_price=30000.0,
                amount=30000.0,
            ),
        ],
    )
    purchase_doc = BusinessDocument(
        transaction_id="PUR-2026-0872",
        document_type="PURCHASE",
        party_name="ABC TECHNOLOGIES PVT. LTD.",
        transaction_date="14 November 2026",
        due_date="29 November 2026",
        subtotal=285000.0,
        tax=51300.0,
        is_tax_inferred=False,
        total_amount=336300.0,
        currency="INR",
        items=[
            InvoiceItem(
                description="Enterprise desktop computer",
                quantity=5.0,
                unit_price=45000.0,
                amount=225000.0,
            ),
            InvoiceItem(
                description="Managed network switch",
                quantity=2.0,
                unit_price=30000.0,
                amount=60000.0,
                raw_ocr_amount=160000.0,
                is_inconsistent=True,
                inconsistency_note="Reconciled to ₹60,000.00.",
            ),
        ],
    )
    s_db, _ = database_module.save_document(sales_doc)
    p_db, _ = database_module.save_document(purchase_doc)
    return s_db, p_db
