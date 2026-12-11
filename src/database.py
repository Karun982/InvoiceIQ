import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, List, Tuple

from sqlalchemy import (
    create_engine,
    Column,
    Integer,
    String,
    Float,
    Boolean,
    ForeignKey,
    event,
    text,
)
from sqlalchemy.orm import declarative_base, sessionmaker, relationship, selectinload

from src.models import collapse_whitespace


# =========================================================
# DATABASE CONFIGURATION
# =========================================================

BASE_DIR = Path(__file__).resolve().parent.parent

DATABASE_PATH = BASE_DIR / "invoiceiq.db"

DATABASE_URL = f"sqlite:///{DATABASE_PATH}"


engine = create_engine(
    DATABASE_URL,
    connect_args={
        "check_same_thread": False
    },
)


@event.listens_for(engine, "connect")
def _set_sqlite_pragma(dbapi_connection, connection_record):
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON;")
    cursor.close()


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


SessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    expire_on_commit=False,
    bind=engine,
)


Base = declarative_base()


# =========================================================
# DOCUMENT MODEL
# =========================================================

class DocumentDB(Base):

    __tablename__ = "documents"

    id = Column(
        Integer,
        primary_key=True,
        index=True,
    )

    transaction_id = Column(
        String,
        unique=True,
        index=True,
        nullable=False,
    )

    document_type = Column(
        String,
        index=True,
        nullable=False,
    )

    party_name = Column(
        String,
        nullable=True,
    )

    transaction_date = Column(
        String,
        nullable=True,
    )

    due_date = Column(
        String,
        nullable=True,
    )

    subtotal = Column(
        Float,
        nullable=True,
    )

    tax = Column(
        Float,
        nullable=True,
    )

    is_tax_inferred = Column(
        Boolean,
        default=False,
        nullable=True,
    )

    total_amount = Column(
        Float,
        nullable=True,
    )

    currency = Column(
        String,
        nullable=True,
    )

    payment_status = Column(
        String,
        nullable=True,
    )

    created_at = Column(
        String,
        nullable=True,
    )

    updated_at = Column(
        String,
        nullable=True,
    )

    items = relationship(
        "InvoiceItemDB",
        back_populates="document",
        cascade="all, delete-orphan",
    )

    tax_breakdown = relationship(
        "DocumentTaxDB",
        back_populates="document",
        cascade="all, delete-orphan",
    )


# =========================================================
# INVOICE ITEM MODEL
# =========================================================

class InvoiceItemDB(Base):

    __tablename__ = "invoice_items"

    id = Column(
        Integer,
        primary_key=True,
        index=True,
    )

    document_id = Column(
        Integer,
        ForeignKey("documents.id"),
    )

    description = Column(
        String,
        nullable=True,
    )

    quantity = Column(
        Float,
        nullable=True,
    )

    unit_price = Column(
        Float,
        nullable=True,
    )

    amount = Column(
        Float,
        nullable=True,
    )

    raw_ocr_amount = Column(
        Float,
        nullable=True,
    )

    is_inconsistent = Column(
        Boolean,
        default=False,
        nullable=True,
    )

    inconsistency_note = Column(
        String,
        nullable=True,
    )

    document = relationship(
        "DocumentDB",
        back_populates="items",
    )


# =========================================================
# DOCUMENT TAX BREAKDOWN MODEL
# =========================================================

class DocumentTaxDB(Base):

    __tablename__ = "document_taxes"

    id = Column(
        Integer,
        primary_key=True,
        index=True,
    )

    document_id = Column(
        Integer,
        ForeignKey("documents.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    tax_type = Column(
        String,
        nullable=False,
    )

    rate = Column(
        Float,
        nullable=True,
    )

    amount = Column(
        Float,
        nullable=False,
    )

    document = relationship(
        "DocumentDB",
        back_populates="tax_breakdown",
    )


# =========================================================
# INITIALIZE DATABASE & SAFE MIGRATIONS
# =========================================================

def init_db():
    Base.metadata.create_all(bind=engine)

    # Safe SQLite column migration check without dropping tables
    with engine.connect() as conn:
        cursor = conn.execute(text("PRAGMA table_info(documents);"))
        doc_columns = [row[1] for row in cursor.fetchall()]
        if "is_tax_inferred" not in doc_columns:
            conn.execute(
                text("ALTER TABLE documents ADD COLUMN is_tax_inferred BOOLEAN DEFAULT 0;")
            )
        if "created_at" not in doc_columns:
            conn.execute(
                text("ALTER TABLE documents ADD COLUMN created_at VARCHAR;")
            )
        if "updated_at" not in doc_columns:
            conn.execute(
                text("ALTER TABLE documents ADD COLUMN updated_at VARCHAR;")
            )

        cursor = conn.execute(text("PRAGMA table_info(invoice_items);"))
        item_columns = [row[1] for row in cursor.fetchall()]
        if "raw_ocr_amount" not in item_columns:
            conn.execute(
                text("ALTER TABLE invoice_items ADD COLUMN raw_ocr_amount FLOAT;")
            )
        if "is_inconsistent" not in item_columns:
            conn.execute(
                text("ALTER TABLE invoice_items ADD COLUMN is_inconsistent BOOLEAN DEFAULT 0;")
            )
        if "inconsistency_note" not in item_columns:
            conn.execute(
                text("ALTER TABLE invoice_items ADD COLUMN inconsistency_note VARCHAR;")
            )

        # Idempotent migration: collapse embedded newlines/extra whitespace in party_name
        rows = conn.execute(
            text("SELECT id, party_name FROM documents WHERE party_name IS NOT NULL;")
        ).fetchall()
        for row_id, raw_party in rows:
            cleaned_party = collapse_whitespace(raw_party)
            if cleaned_party != raw_party:
                conn.execute(
                    text("UPDATE documents SET party_name = :party_name WHERE id = :id;"),
                    {"party_name": cleaned_party, "id": row_id},
                )
        conn.commit()


# =========================================================
# SAVE DOCUMENT
# =========================================================

def save_document(document, update_existing: bool = True) -> Tuple[DocumentDB, bool]:
    """
    Save a business document and its line items to SQLite.
    If a document with the same transaction_id exists:
      - If update_existing is True, updates fields and line items, returning (doc, False).
      - If update_existing is False, returns (doc, False) without modifying.
    If it is a new document, inserts and returns (doc, True).
    """
    db = SessionLocal()

    try:
        tx_id = (getattr(document, "transaction_id", None) or "").strip()
        if not tx_id:
            tx_id = f"AUTO-{uuid.uuid4().hex[:12].upper()}"

        doc_type = (getattr(document, "document_type", None) or "OTHER").strip().upper()
        cleaned_party = collapse_whitespace(getattr(document, "party_name", None))
        now_iso = _utc_now_iso()

        existing_document = (
            db.query(DocumentDB)
            .filter(
                DocumentDB.transaction_id == tx_id
            )
            .first()
        )

        # -------------------------------------------------
        # DUPLICATE / EXISTING DOCUMENT HANDLING
        # -------------------------------------------------
        if existing_document:
            if update_existing:
                if doc_type:
                    existing_document.document_type = doc_type
                if document.party_name is not None:
                    existing_document.party_name = cleaned_party
                if document.transaction_date is not None:
                    existing_document.transaction_date = document.transaction_date
                if document.due_date is not None:
                    existing_document.due_date = document.due_date
                if document.subtotal is not None:
                    existing_document.subtotal = document.subtotal
                if document.tax is not None:
                    existing_document.tax = document.tax
                if getattr(document, "is_tax_inferred", None) is not None:
                    existing_document.is_tax_inferred = document.is_tax_inferred
                if document.total_amount is not None:
                    existing_document.total_amount = document.total_amount
                if document.currency is not None:
                    existing_document.currency = document.currency
                if document.payment_status is not None:
                    existing_document.payment_status = document.payment_status
                existing_document.updated_at = now_iso

                # Replace line items to match latest extracted document (including empty list)
                if getattr(document, "items", None) is not None:
                    existing_document.items.clear()
                    for item in document.items:
                        db_item = InvoiceItemDB(
                            description=item.description,
                            quantity=item.quantity,
                            unit_price=item.unit_price,
                            amount=item.amount,
                            raw_ocr_amount=getattr(item, "raw_ocr_amount", None),
                            is_inconsistent=getattr(item, "is_inconsistent", False),
                            inconsistency_note=getattr(item, "inconsistency_note", None),
                        )
                        existing_document.items.append(db_item)

                # Replace tax breakdown rows to match latest extracted document
                if getattr(document, "tax_breakdown", None) is not None:
                    existing_document.tax_breakdown.clear()
                    for tax_item in document.tax_breakdown:
                        db_tax = DocumentTaxDB(
                            tax_type=tax_item.tax_type,
                            rate=getattr(tax_item, "rate", None),
                            amount=tax_item.amount,
                        )
                        existing_document.tax_breakdown.append(db_tax)

                db.commit()
                db.refresh(existing_document)

            _ = list(existing_document.items)
            _ = list(existing_document.tax_breakdown)
            return existing_document, False

        # -------------------------------------------------
        # CREATE NEW DOCUMENT
        # -------------------------------------------------
        db_document = DocumentDB(
            transaction_id=tx_id,
            document_type=doc_type,
            party_name=cleaned_party,
            transaction_date=document.transaction_date,
            due_date=document.due_date,
            subtotal=document.subtotal,
            tax=document.tax,
            is_tax_inferred=getattr(document, "is_tax_inferred", False),
            total_amount=document.total_amount,
            currency=document.currency,
            payment_status=document.payment_status,
            created_at=now_iso,
            updated_at=now_iso,
        )

        for item in document.items:
            db_item = InvoiceItemDB(
                description=item.description,
                quantity=item.quantity,
                unit_price=item.unit_price,
                amount=item.amount,
                raw_ocr_amount=getattr(item, "raw_ocr_amount", None),
                is_inconsistent=getattr(item, "is_inconsistent", False),
                inconsistency_note=getattr(item, "inconsistency_note", None),
            )
            db_document.items.append(db_item)

        for tax_item in getattr(document, "tax_breakdown", None) or []:
            db_tax = DocumentTaxDB(
                tax_type=tax_item.tax_type,
                rate=getattr(tax_item, "rate", None),
                amount=tax_item.amount,
            )
            db_document.tax_breakdown.append(db_tax)

        db.add(db_document)
        db.commit()
        db.refresh(db_document)

        _ = list(db_document.items)
        _ = list(db_document.tax_breakdown)
        return db_document, True

    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


# =========================================================
# GET ALL DOCUMENTS
# =========================================================

def get_all_documents(limit: Optional[int] = None, offset: int = 0) -> List[DocumentDB]:
    db = SessionLocal()
    try:
        query = (
            db.query(DocumentDB)
            .options(
                selectinload(DocumentDB.items),
                selectinload(DocumentDB.tax_breakdown),
            )
            .order_by(DocumentDB.id.desc())
        )
        if offset:
            query = query.offset(offset)
        if limit is not None:
            query = query.limit(limit)
        return query.all()
    finally:
        db.close()


def count_documents() -> int:
    db = SessionLocal()
    try:
        return db.query(DocumentDB).count()
    finally:
        db.close()


# =========================================================
# GET DOCUMENT BY ID
# =========================================================

def get_document_by_id(document_id: int) -> Optional[DocumentDB]:
    db = SessionLocal()
    try:
        return (
            db.query(DocumentDB)
            .options(
                selectinload(DocumentDB.items),
                selectinload(DocumentDB.tax_breakdown),
            )
            .filter(DocumentDB.id == document_id)
            .first()
        )
    finally:
        db.close()


# =========================================================
# UPDATE / DELETE DOCUMENT
# =========================================================

def update_document(document_id: int, updates: dict) -> Optional[DocumentDB]:
    """Update mutable metadata/financial fields on an existing document."""
    db = SessionLocal()
    try:
        doc = (
            db.query(DocumentDB)
            .options(
                selectinload(DocumentDB.items),
                selectinload(DocumentDB.tax_breakdown),
            )
            .filter(DocumentDB.id == document_id)
            .first()
        )
        if doc is None:
            return None

        allowed_fields = {
            "document_type",
            "party_name",
            "transaction_date",
            "due_date",
            "subtotal",
            "tax",
            "is_tax_inferred",
            "total_amount",
            "currency",
            "payment_status",
        }
        for key, value in updates.items():
            if key in allowed_fields:
                if key == "document_type" and isinstance(value, str):
                    value = value.strip().upper()
                elif key == "party_name":
                    value = collapse_whitespace(value)
                setattr(doc, key, value)

        doc.updated_at = _utc_now_iso()
        db.commit()
        db.refresh(doc)
        _ = list(doc.items)
        _ = list(doc.tax_breakdown)
        return doc
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def delete_document(document_id: int) -> bool:
    """Delete a document and its cascaded line items by ID."""
    db = SessionLocal()
    try:
        doc = (
            db.query(DocumentDB)
            .filter(DocumentDB.id == document_id)
            .first()
        )
        if doc is None:
            return False
        db.delete(doc)
        db.commit()
        return True
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


# =========================================================
# RESET ALL DEMO DATA
# =========================================================

def reset_database():
    db = SessionLocal()
    try:
        # Delete child records first
        db.query(DocumentTaxDB).delete(synchronize_session=False)
        db.query(InvoiceItemDB).delete(synchronize_session=False)
        # Delete documents
        db.query(DocumentDB).delete(synchronize_session=False)
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
