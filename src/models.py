from pydantic import BaseModel
from typing import Optional, List


def collapse_whitespace(value: Optional[str]) -> Optional[str]:
    """Collapse all whitespace (including newlines) into single spaces, None-safe."""
    if value is None:
        return None
    collapsed = " ".join(str(value).split())
    return collapsed if collapsed else None


class InvoiceItem(BaseModel):
    description: str
    quantity: Optional[float] = None
    unit_price: Optional[float] = None
    amount: Optional[float] = None
    raw_ocr_amount: Optional[float] = None
    is_inconsistent: Optional[bool] = False
    inconsistency_note: Optional[str] = None


class TaxBreakdownItem(BaseModel):
    tax_type: str
    rate: Optional[float] = None
    amount: float


class BusinessDocument(BaseModel):
    transaction_id: Optional[str] = None
    document_type: str
    party_name: Optional[str] = None
    transaction_date: Optional[str] = None
    due_date: Optional[str] = None

    subtotal: Optional[float] = None
    tax: Optional[float] = None
    is_tax_inferred: Optional[bool] = False
    tax_breakdown: List[TaxBreakdownItem] = []
    breakdown_mismatch: Optional[bool] = False
    total_amount: Optional[float] = None

    currency: Optional[str] = None
    payment_status: Optional[str] = None

    items: List[InvoiceItem] = []
