import os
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
    UniqueConstraint,
    event,
    text,
)
from sqlalchemy.orm import declarative_base, sessionmaker, relationship, selectinload

from src.models import collapse_whitespace


# =========================================================
# DATABASE CONFIGURATION
# =========================================================

BASE_DIR = Path(__file__).resolve().parent.parent


def _resolve_database_url() -> Tuple[Path, str]:
    env_url = (os.getenv("DATABASE_URL") or "").strip()
    if env_url:
        if env_url.startswith("postgres://"):
            env_url = "postgresql://" + env_url[len("postgres://"):]
        return BASE_DIR / "invoiceiq.db", env_url

    # Vercel's deployment filesystem (/var/task) is read-only; /tmp is writable.
    if os.getenv("VERCEL"):
        db_path = Path("/tmp/invoiceiq.db")
    else:
        db_path = BASE_DIR / "invoiceiq.db"
    return db_path, f"sqlite:///{db_path}"


DATABASE_PATH, DATABASE_URL = _resolve_database_url()
IS_SQLITE = DATABASE_URL.startswith("sqlite")

_engine_kwargs = {"pool_pre_ping": True}
if IS_SQLITE:
    _engine_kwargs["connect_args"] = {"check_same_thread": False}

engine = create_engine(DATABASE_URL, **_engine_kwargs)


if IS_SQLITE:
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
    __table_args__ = (
        UniqueConstraint("session_id", "transaction_id", name="uq_session_transaction_id"),
    )

    id = Column(
        Integer,
        primary_key=True,
        index=True,
    )

    session_id = Column(
        String,
        index=True,
        nullable=True,
    )

    transaction_id = Column(
        String,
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

    breakdown_mismatch = Column(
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

    with engine.connect() as conn:
        if DATABASE_URL.startswith("sqlite"):
            # Safe SQLite column migration check without dropping tables
            cursor = conn.execute(text("PRAGMA table_info(documents);"))
            doc_columns = [row[1] for row in cursor.fetchall()]
            if "is_tax_inferred" not in doc_columns:
                conn.execute(
                    text("ALTER TABLE documents ADD COLUMN is_tax_inferred BOOLEAN DEFAULT 0;")
                )
            if "breakdown_mismatch" not in doc_columns:
                conn.execute(
                    text("ALTER TABLE documents ADD COLUMN breakdown_mismatch BOOLEAN DEFAULT 0;")
                )
            if "session_id" not in doc_columns:
                conn.execute(
                    text("ALTER TABLE documents ADD COLUMN session_id VARCHAR;")
                )
            conn.execute(
                text("CREATE INDEX IF NOT EXISTS ix_documents_session_id ON documents (session_id);")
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

            # Migrate legacy global UNIQUE(transaction_id) to per-session UNIQUE(session_id, transaction_id)
            table_sql_row = conn.execute(
                text("SELECT sql FROM sqlite_master WHERE type='table' AND name='documents';")
            ).fetchone()
            table_sql = (table_sql_row[0] if table_sql_row else "") or ""
            if "uq_session_transaction_id" not in table_sql:
                conn.commit()
                conn.execute(text("PRAGMA foreign_keys=OFF;"))
                conn.execute(
                    text(
                        """
                        CREATE TABLE documents_new (
                            id INTEGER NOT NULL PRIMARY KEY,
                            session_id VARCHAR,
                            transaction_id VARCHAR NOT NULL,
                            document_type VARCHAR NOT NULL,
                            party_name VARCHAR,
                            transaction_date VARCHAR,
                            due_date VARCHAR,
                            subtotal FLOAT,
                            tax FLOAT,
                            is_tax_inferred BOOLEAN DEFAULT 0,
                            breakdown_mismatch BOOLEAN DEFAULT 0,
                            total_amount FLOAT,
                            currency VARCHAR,
                            payment_status VARCHAR,
                            created_at VARCHAR,
                            updated_at VARCHAR,
                            CONSTRAINT uq_session_transaction_id UNIQUE (session_id, transaction_id)
                        );
                        """
                    )
                )
                conn.execute(
                    text(
                        """
                        INSERT INTO documents_new (
                            id, session_id, transaction_id, document_type, party_name,
                            transaction_date, due_date, subtotal, tax, is_tax_inferred,
                            breakdown_mismatch, total_amount, currency, payment_status,
                            created_at, updated_at
                        )
                        SELECT
                            id, session_id, transaction_id, document_type, party_name,
                            transaction_date, due_date, subtotal, tax, is_tax_inferred,
                            breakdown_mismatch, total_amount, currency, payment_status,
                            created_at, updated_at
                        FROM documents;
                        """
                    )
                )
                conn.execute(text("DROP TABLE documents;"))
                conn.execute(text("ALTER TABLE documents_new RENAME TO documents;"))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_documents_id ON documents (id);"))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_documents_session_id ON documents (session_id);"))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_documents_transaction_id ON documents (transaction_id);"))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_documents_document_type ON documents (document_type);"))
                conn.commit()
                conn.execute(text("PRAGMA foreign_keys=ON;"))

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

def save_document(
    document,
    update_existing: bool = True,
    session_id: Optional[str] = None,
) -> Tuple[DocumentDB, bool]:
    """
    Save a business document and its line items to SQLite.
    If a document with the same transaction_id (within the same session_id) exists:
      - If update_existing is True, updates fields and line items, returning (doc, False).
      - If update_existing is False, returns (doc, False) without modifying.
    If it is a new document, inserts and returns (doc, True).
    """
    db = SessionLocal()

    try:
        tx_id = (getattr(document, "transaction_id", None) or "").strip()
        if not tx_id:
            tx_id = f"AUTO-{uuid.uuid4().hex[:12].upper()}"

        norm_session_id = (session_id or "").strip() or None
        doc_type = (getattr(document, "document_type", None) or "OTHER").strip().upper()
        cleaned_party = collapse_whitespace(getattr(document, "party_name", None))
        now_iso = _utc_now_iso()

        existing_query = db.query(DocumentDB).filter(DocumentDB.transaction_id == tx_id)
        if norm_session_id is not None:
            existing_query = existing_query.filter(DocumentDB.session_id == norm_session_id)
        else:
            existing_query = existing_query.filter(DocumentDB.session_id.is_(None))
        existing_document = existing_query.first()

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
                if getattr(document, "breakdown_mismatch", None) is not None:
                    existing_document.breakdown_mismatch = document.breakdown_mismatch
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
            session_id=norm_session_id,
            transaction_id=tx_id,
            document_type=doc_type,
            party_name=cleaned_party,
            transaction_date=document.transaction_date,
            due_date=document.due_date,
            subtotal=document.subtotal,
            tax=document.tax,
            is_tax_inferred=getattr(document, "is_tax_inferred", False),
            breakdown_mismatch=getattr(document, "breakdown_mismatch", False),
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

def get_all_documents(
    limit: Optional[int] = None,
    offset: int = 0,
    session_id: Optional[str] = None,
) -> List[DocumentDB]:
    db = SessionLocal()
    try:
        norm_session_id = (session_id or "").strip() or None
        query = (
            db.query(DocumentDB)
            .options(
                selectinload(DocumentDB.items),
                selectinload(DocumentDB.tax_breakdown),
            )
        )
        if norm_session_id is not None:
            query = query.filter(DocumentDB.session_id == norm_session_id)
        query = query.order_by(DocumentDB.id.desc())
        if offset:
            query = query.offset(offset)
        if limit is not None:
            query = query.limit(limit)
        return query.all()
    finally:
        db.close()


def count_documents(session_id: Optional[str] = None) -> int:
    db = SessionLocal()
    try:
        norm_session_id = (session_id or "").strip() or None
        query = db.query(DocumentDB)
        if norm_session_id is not None:
            query = query.filter(DocumentDB.session_id == norm_session_id)
        return query.count()
    finally:
        db.close()


# =========================================================
# GET DOCUMENT BY ID
# =========================================================

def get_document_by_id(
    document_id: int,
    session_id: Optional[str] = None,
) -> Optional[DocumentDB]:
    db = SessionLocal()
    try:
        norm_session_id = (session_id or "").strip() or None
        query = (
            db.query(DocumentDB)
            .options(
                selectinload(DocumentDB.items),
                selectinload(DocumentDB.tax_breakdown),
            )
            .filter(DocumentDB.id == document_id)
        )
        if norm_session_id is not None:
            query = query.filter(DocumentDB.session_id == norm_session_id)
        return query.first()
    finally:
        db.close()


# =========================================================
# UPDATE / DELETE DOCUMENT
# =========================================================

def update_document(
    document_id: int,
    updates: dict,
    session_id: Optional[str] = None,
) -> Optional[DocumentDB]:
    """Update mutable metadata/financial fields on an existing document."""
    db = SessionLocal()
    try:
        norm_session_id = (session_id or "").strip() or None
        query = (
            db.query(DocumentDB)
            .options(
                selectinload(DocumentDB.items),
                selectinload(DocumentDB.tax_breakdown),
            )
            .filter(DocumentDB.id == document_id)
        )
        if norm_session_id is not None:
            query = query.filter(DocumentDB.session_id == norm_session_id)
        doc = query.first()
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
            "breakdown_mismatch",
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


def delete_document(
    document_id: int,
    session_id: Optional[str] = None,
) -> bool:
    """Delete a document and its cascaded line items by ID."""
    db = SessionLocal()
    try:
        norm_session_id = (session_id or "").strip() or None
        query = db.query(DocumentDB).filter(DocumentDB.id == document_id)
        if norm_session_id is not None:
            query = query.filter(DocumentDB.session_id == norm_session_id)
        doc = query.first()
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


def clear_session_documents(session_id: str) -> int:
    """Delete all documents (and cascaded items/taxes) belonging to a session."""
    norm_session_id = (session_id or "").strip()
    if not norm_session_id:
        return 0
    db = SessionLocal()
    try:
        docs = (
            db.query(DocumentDB)
            .filter(DocumentDB.session_id == norm_session_id)
            .all()
        )
        count = len(docs)
        for doc in docs:
            db.delete(doc)
        db.commit()
        return count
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
