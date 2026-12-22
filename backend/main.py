import hmac
import logging
import os
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path
from typing import List, Literal, Optional

from fastapi import (
    Depends,
    FastAPI,
    File,
    Form,
    Header,
    HTTPException,
    Query,
    UploadFile,
)
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from src.agent import ask_business_agent
from src.analytics import (
    calculate_currency_breakdown,
    calculate_estimated_profit,
    calculate_expenses,
    calculate_net_balance,
    calculate_net_tax,
    calculate_purchase_subtotal,
    calculate_purchase_tax,
    calculate_purchases,
    calculate_revenue,
    calculate_sales_subtotal,
    calculate_sales_tax,
    calculate_total_tax,
    calculate_tax_breakdown,
)
from src.models import collapse_whitespace
from src.classifier import classify_document
from src.database import (
    clear_session_documents,
    count_documents,
    delete_document,
    get_all_documents,
    get_document_by_id,
    init_db,
    reset_database,
    save_document,
    update_document,
)
from src.invoice_processor import extract_invoice

logger = logging.getLogger(__name__)

MAX_UPLOAD_BYTES = int(os.getenv("MAX_UPLOAD_BYTES", str(10 * 1024 * 1024)))
UPLOAD_CHUNK_SIZE = 1024 * 1024
ALLOWED_DOCUMENT_TYPES = {"SALES", "PURCHASE", "EXPENSE", "OTHER"}


def _get_cors_origins() -> List[str]:
    raw = os.getenv(
        "CORS_ORIGINS",
        "http://127.0.0.1:5500,http://localhost:5500",
    )
    origins = [origin.strip() for origin in raw.split(",") if origin.strip()]
    for env_var in ("VERCEL_URL", "VERCEL_PROJECT_PRODUCTION_URL"):
        host = (os.getenv(env_var) or "").strip()
        if host:
            origin = host if host.startswith("http") else f"https://{host}"
            if origin not in origins:
                origins.append(origin)
    return origins or ["http://127.0.0.1:5500", "http://localhost:5500"]


def verify_api_key(
    x_api_key: Optional[str] = Header(default=None, alias="X-API-Key"),
) -> None:
    expected = os.getenv("INVOICEIQ_API_KEY")
    if expected and (not x_api_key or not hmac.compare_digest(x_api_key, expected)):
        raise HTTPException(status_code=401, detail="Invalid or missing API key.")


def verify_admin_key(
    x_api_key: Optional[str] = Header(default=None, alias="X-API-Key"),
) -> None:
    expected = os.getenv("ADMIN_API_KEY") or os.getenv("INVOICEIQ_API_KEY")
    if expected and (not x_api_key or not hmac.compare_digest(x_api_key, expected)):
        raise HTTPException(status_code=401, detail="Invalid or missing admin API key.")


def _validate_magic_bytes(extension: str, header: bytes) -> bool:
    if extension == ".pdf":
        return header.startswith(b"%PDF-")
    if extension == ".png":
        return header.startswith(b"\x89PNG\r\n\x1a\n")
    if extension in {".jpg", ".jpeg"}:
        return header.startswith(b"\xff\xd8\xff")
    return False


def _serialize_document_summary(doc) -> dict:
    return {
        "id": doc.id,
        "transaction_id": doc.transaction_id,
        "document_type": doc.document_type,
        "party_name": doc.party_name,
        "transaction_date": doc.transaction_date,
        "due_date": doc.due_date,
        "subtotal": doc.subtotal,
        "tax": doc.tax,
        "is_tax_inferred": getattr(doc, "is_tax_inferred", False),
        "breakdown_mismatch": getattr(doc, "breakdown_mismatch", False),
        "total_amount": doc.total_amount,
        "currency": doc.currency,
        "payment_status": doc.payment_status,
        "created_at": getattr(doc, "created_at", None),
        "updated_at": getattr(doc, "updated_at", None),
    }


def _serialize_document_detail(doc) -> dict:
    data = _serialize_document_summary(doc)
    data["items"] = [
        {
            "id": item.id,
            "description": item.description,
            "quantity": item.quantity,
            "unit_price": item.unit_price,
            "amount": item.amount,
            "raw_ocr_amount": getattr(item, "raw_ocr_amount", None),
            "is_inconsistent": getattr(item, "is_inconsistent", False),
            "inconsistency_note": getattr(item, "inconsistency_note", None),
        }
        for item in doc.items
    ]
    data["tax_breakdown"] = [
        {
            "id": tax_item.id,
            "tax_type": tax_item.tax_type,
            "rate": tax_item.rate,
            "amount": tax_item.amount,
        }
        for tax_item in (getattr(doc, "tax_breakdown", None) or [])
    ]
    return data


# =========================================================
# FASTAPI APP & LIFESPAN
# =========================================================

@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    yield


app = FastAPI(
    title="InvoiceIQ API",
    description="AI-powered invoice processing and business analytics API",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=_get_cors_origins(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"
if FRONTEND_DIR.is_dir():
    app.mount("/ui", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="ui")


# =========================================================
# ROOT & HEALTH
# =========================================================

@app.get("/")
def root():
    return {
        "message": "InvoiceIQ API is running",
        "status": "online",
    }


@app.get("/api/health")
def health():
    return {
        "status": "healthy",
        "service": "InvoiceIQ",
    }


# =========================================================
# DOCUMENT UPLOAD
# =========================================================

@app.post("/api/documents/upload", dependencies=[Depends(verify_api_key)])
async def upload_document(
    file: UploadFile = File(...),
    document_type: Optional[str] = Form(None),
    x_session_id: Optional[str] = Header(default=None, alias="X-Session-Id"),
):
    if not file.filename:
        raise HTTPException(
            status_code=400,
            detail="A filename is required.",
        )

    allowed_extensions = {".pdf", ".png", ".jpg", ".jpeg"}
    extension = os.path.splitext(file.filename)[1].lower()

    if extension not in allowed_extensions:
        raise HTTPException(
            status_code=400,
            detail="Only PDF, PNG, JPG, and JPEG files are supported.",
        )

    temp_path = None

    try:
        total_bytes = 0
        header_bytes = b""

        with tempfile.NamedTemporaryFile(delete=False, suffix=extension) as temp_file:
            temp_path = temp_file.name
            while True:
                chunk = await file.read(UPLOAD_CHUNK_SIZE)
                if not chunk:
                    break
                if not header_bytes:
                    header_bytes = chunk[:16]
                total_bytes += len(chunk)
                if total_bytes > MAX_UPLOAD_BYTES:
                    raise HTTPException(
                        status_code=413,
                        detail=f"File exceeds maximum allowed size of {MAX_UPLOAD_BYTES // (1024 * 1024)} MB.",
                    )
                temp_file.write(chunk)

        if total_bytes == 0:
            raise HTTPException(
                status_code=400,
                detail="Uploaded file is empty.",
            )

        if not _validate_magic_bytes(extension, header_bytes):
            raise HTTPException(
                status_code=400,
                detail="File content does not match its declared extension.",
            )

        user_type = (document_type or "").strip().upper()
        initial_type = user_type if user_type in ALLOWED_DOCUMENT_TYPES else "OTHER"

        document = await run_in_threadpool(
            extract_invoice,
            temp_path,
            document_type=initial_type,
        )

        if user_type in ALLOWED_DOCUMENT_TYPES:
            document.document_type = user_type
        else:
            try:
                document.document_type = await run_in_threadpool(
                    classify_document,
                    document,
                )
            except Exception as exc:
                logger.warning("Classification fallback to OTHER: %s", exc)
                document.document_type = "OTHER"

        saved_document, is_new = await run_in_threadpool(
            save_document,
            document,
            True,
            x_session_id,
        )

        return {
            "success": True,
            "message": (
                "Document processed and saved successfully."
                if is_new
                else "Document already exists; existing record updated."
            ),
            "duplicate": not is_new,
            "document": _serialize_document_summary(saved_document),
        }

    except HTTPException:
        raise

    except ValueError as exc:
        logger.warning("Invoice extraction rejected document: %s", exc)
        raise HTTPException(
            status_code=422,
            detail="Could not extract structured invoice data from this document.",
        )

    except Exception:
        logger.exception("Unexpected error during document upload")
        raise HTTPException(
            status_code=500,
            detail="Document processing failed due to an internal error.",
        )

    finally:
        if temp_path and os.path.exists(temp_path):
            os.remove(temp_path)


# =========================================================
# DOCUMENTS CRUD
# =========================================================

@app.get("/api/documents", dependencies=[Depends(verify_api_key)])
def get_documents(
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    x_session_id: Optional[str] = Header(default=None, alias="X-Session-Id"),
):
    documents = get_all_documents(limit=limit, offset=offset, session_id=x_session_id)
    total = count_documents(session_id=x_session_id)

    return {
        "success": True,
        "total": total,
        "limit": limit,
        "offset": offset,
        "documents": [_serialize_document_summary(doc) for doc in documents],
    }


@app.delete("/api/documents", dependencies=[Depends(verify_api_key)])
def clear_documents_for_session(
    x_session_id: Optional[str] = Header(default=None, alias="X-Session-Id"),
):
    session_id = (x_session_id or "").strip()
    if not session_id:
        raise HTTPException(status_code=400, detail="X-Session-Id header is required.")
    deleted_count = clear_session_documents(session_id)
    return {
        "success": True,
        "deleted_count": deleted_count,
        "message": f"Cleared {deleted_count} document(s) for this session.",
    }


@app.get("/api/documents/{document_id}", dependencies=[Depends(verify_api_key)])
def get_document_details(
    document_id: int,
    x_session_id: Optional[str] = Header(default=None, alias="X-Session-Id"),
):
    document = get_document_by_id(document_id, session_id=x_session_id)
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found")

    return _serialize_document_detail(document)


class DocumentUpdateRequest(BaseModel):
    document_type: Optional[Literal["SALES", "PURCHASE", "EXPENSE", "OTHER"]] = None
    party_name: Optional[str] = None
    transaction_date: Optional[str] = None
    due_date: Optional[str] = None
    subtotal: Optional[float] = None
    tax: Optional[float] = None
    is_tax_inferred: Optional[bool] = None
    total_amount: Optional[float] = None
    currency: Optional[str] = None
    payment_status: Optional[Literal["PAID", "UNPAID", "PARTIAL", "OVERDUE", "UNKNOWN"]] = None


@app.patch("/api/documents/{document_id}", dependencies=[Depends(verify_api_key)])
def patch_document(
    document_id: int,
    payload: DocumentUpdateRequest,
    x_session_id: Optional[str] = Header(default=None, alias="X-Session-Id"),
):
    updates = payload.model_dump(exclude_unset=True)
    if not updates:
        raise HTTPException(status_code=400, detail="No fields supplied to update.")
    if "party_name" in updates:
        updates["party_name"] = collapse_whitespace(updates["party_name"])

    updated = update_document(document_id, updates, session_id=x_session_id)
    if updated is None:
        raise HTTPException(status_code=404, detail="Document not found")

    return {
        "success": True,
        "document": _serialize_document_detail(updated),
    }


@app.delete("/api/documents/{document_id}", dependencies=[Depends(verify_api_key)])
def remove_document(
    document_id: int,
    x_session_id: Optional[str] = Header(default=None, alias="X-Session-Id"),
):
    deleted = delete_document(document_id, session_id=x_session_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Document not found")

    return {
        "success": True,
        "message": "Document deleted successfully.",
    }


# =========================================================
# ANALYTICS
# =========================================================

@app.get("/api/analytics/summary", dependencies=[Depends(verify_api_key)])
def analytics_summary(
    x_session_id: Optional[str] = Header(default=None, alias="X-Session-Id"),
):
    documents = get_all_documents(session_id=x_session_id)
    by_currency = calculate_currency_breakdown(documents)
    currencies = list(by_currency.keys())

    return {
        "success": True,
        "revenue": calculate_revenue(documents),
        "purchases": calculate_purchases(documents),
        "expenses": calculate_expenses(documents),
        "net_balance": calculate_net_balance(documents),
        "estimated_profit": calculate_estimated_profit(documents),
        "sales_subtotal": calculate_sales_subtotal(documents),
        "purchase_subtotal": calculate_purchase_subtotal(documents),
        "sales_tax": calculate_sales_tax(documents),
        "purchase_tax": calculate_purchase_tax(documents),
        "total_tax": calculate_total_tax(documents),
        "net_tax": calculate_net_tax(documents),
        "tax_breakdown": calculate_tax_breakdown(documents),
        "document_count": len(documents),
        "currencies": currencies,
        "has_mixed_currencies": len(currencies) > 1,
        "by_currency": by_currency,
    }


# =========================================================
# RESET DEMO DATA
# =========================================================

@app.post("/api/reset", dependencies=[Depends(verify_admin_key)])
def reset_demo_data():
    try:
        reset_database()
        return {
            "success": True,
            "message": "All demo data has been reset successfully.",
        }
    except Exception:
        logger.exception("Database reset failed")
        raise HTTPException(
            status_code=500,
            detail="Database reset failed due to an internal error.",
        )


# =========================================================
# AI INVOICE CHAT
# =========================================================

class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(..., min_length=1, max_length=8000)


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=8000)
    document_id: Optional[int] = None
    history: Optional[List[ChatMessage]] = None


@app.post("/api/chat", dependencies=[Depends(verify_api_key)])
def chat(
    request: ChatRequest,
    x_session_id: Optional[str] = Header(default=None, alias="X-Session-Id"),
):
    question = request.message.strip()
    if not question:
        raise HTTPException(status_code=400, detail="Message cannot be empty.")

    try:
        if request.document_id is not None:
            document = get_document_by_id(request.document_id, session_id=x_session_id)
            if document is None:
                raise HTTPException(
                    status_code=404,
                    detail="Selected invoice not found.",
                )

        history_payload = (
            [turn.model_dump() for turn in request.history]
            if request.history
            else None
        )

        answer = ask_business_agent(
            question,
            document_id=request.document_id,
            history=history_payload,
            session_id=x_session_id,
        )

        return {
            "success": True,
            "answer": answer,
        }

    except HTTPException:
        raise

    except Exception:
        logger.exception("Chat processing failed")
        raise HTTPException(
            status_code=500,
            detail="Chat processing failed due to an internal error.",
        )
