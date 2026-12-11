import logging
import math
import os
import re
from datetime import date, datetime
from typing import Optional, List, Tuple, Any

from dotenv import load_dotenv
from azure.ai.documentintelligence import DocumentIntelligenceClient
from azure.core.credentials import AzureKeyCredential

from src.models import BusinessDocument, InvoiceItem, TaxBreakdownItem, collapse_whitespace

logger = logging.getLogger(__name__)


# ============================================================
# LOAD ENVIRONMENT VARIABLES
# ============================================================

load_dotenv()


# ============================================================
# AZURE DOCUMENT INTELLIGENCE CLIENT
# ============================================================

DOCUMENT_INTELLIGENCE_ENDPOINT = os.getenv("DOCUMENT_INTELLIGENCE_ENDPOINT")
DOCUMENT_INTELLIGENCE_API_KEY = os.getenv("DOCUMENT_INTELLIGENCE_API_KEY")

_document_client = None


def get_document_client() -> DocumentIntelligenceClient:
    """Lazily initialize and return the DocumentIntelligenceClient."""
    global _document_client
    if _document_client is None:
        endpoint = os.getenv("DOCUMENT_INTELLIGENCE_ENDPOINT")
        api_key = os.getenv("DOCUMENT_INTELLIGENCE_API_KEY")
        if not endpoint:
            raise RuntimeError("DOCUMENT_INTELLIGENCE_ENDPOINT is not set.")
        if not api_key:
            raise RuntimeError("DOCUMENT_INTELLIGENCE_API_KEY is not set.")
        _document_client = DocumentIntelligenceClient(
            endpoint=endpoint,
            credential=AzureKeyCredential(api_key),
        )
    return _document_client


# For backwards-compatibility with direct imports
if DOCUMENT_INTELLIGENCE_ENDPOINT and DOCUMENT_INTELLIGENCE_API_KEY:
    try:
        document_client = get_document_client()
    except Exception:
        document_client = None
else:
    document_client = None


# ============================================================
# FIELD HELPERS
# ============================================================

def get_field(fields: Any, name: str) -> Any:
    """Safely get a field from Azure Document Intelligence or a dict."""
    if not fields:
        return None

    if isinstance(fields, dict):
        if name in fields:
            return fields[name]
        for key, value in fields.items():
            if key.lower() == name.lower():
                return value
        return None

    # Object with attributes
    val = getattr(fields, name, None)
    if val is not None:
        return val

    # Case-insensitive attribute lookup
    name_lower = name.lower()
    for attr in dir(fields):
        if attr.lower() == name_lower:
            return getattr(fields, attr, None)

    return None


def get_field_value(field: Any) -> Any:
    """Extract the actual value from an Azure DI field, dict, or primitive."""
    if field is None:
        return None

    # If it is already a list or tuple, return directly
    if isinstance(field, (list, tuple)):
        return field

    # If it is already a primitive or datetime/date, return directly
    if isinstance(field, (int, float, bool, date, datetime)):
        return field

    if isinstance(field, str):
        return field.strip()

    # If it is an Azure SDK DocumentField or similar model
    for attr in (
        "value_string",
        "value_number",
        "value_integer",
        "value_date",
        "value_time",
        "value_currency",
        "value_array",
        "value_object",
        "content",
    ):
        val = getattr(field, attr, None)
        if val is not None:
            return val

    # If it is a dictionary
    if isinstance(field, dict):
        for key in (
            "value_string", "valueString",
            "value_number", "valueNumber",
            "value_integer", "valueInteger",
            "value_date", "valueDate",
            "value_currency", "valueCurrency",
            "value_array", "valueArray",
            "value_object", "valueObject",
            "amount",
            "content",
            "value",
        ):
            if key in field and field[key] is not None:
                return field[key]

    return None


def clean_text(value: Any) -> Optional[str]:
    """Convert a value to clean single-line text with normalized whitespace."""
    if value is None:
        return None

    text = re.sub(r"\s+", " ", str(value)).strip()
    return text if text else None


def normalize_number(value: Any) -> Optional[float]:
    """Convert numbers, currency values, or strings into finite float."""
    if value is None or isinstance(value, bool):
        return None

    if isinstance(value, (int, float)):
        num = float(value)
        return num if math.isfinite(num) else None

    # Azure currency object
    amount = getattr(value, "amount", None)
    if amount is not None:
        try:
            num = float(amount)
            return num if math.isfinite(num) else None
        except (TypeError, ValueError):
            pass

    # Dictionary currency object
    if isinstance(value, dict):
        for key in ("amount", "value", "value_number", "valueNumber"):
            if key in value and value[key] is not None:
                try:
                    num = float(value[key])
                    return num if math.isfinite(num) else None
                except (TypeError, ValueError):
                    pass

    # String number
    if isinstance(value, str):
        cleaned = value.strip()
        # Strip Indian "/-" suffix before removing currency symbols, preserving minus signs
        cleaned = re.sub(r"/-", "", cleaned)
        cleaned = re.sub(r"(?i)\b(inr|rs\.?|usd|eur|gbp)\b", "", cleaned)
        cleaned = re.sub(r"[₹$€£¥/\\]", "", cleaned)
        cleaned = cleaned.replace(",", "").strip()
        # Collapse spaces after a leading sign (e.g. "- 500.00" -> "-500.00")
        cleaned = re.sub(r"^([+-])\s+", r"\1", cleaned)

        # Handle accounting negative format: (100.00)
        is_negative = False
        if cleaned.startswith("(") and cleaned.endswith(")"):
            is_negative = True
            cleaned = cleaned[1:-1].strip()

        match = re.search(r"[-+]?\d*\.?\d+", cleaned)
        if match:
            try:
                num = float(match.group(0))
                if not math.isfinite(num):
                    return None
                return -num if is_negative else num
            except (TypeError, ValueError):
                return None

    return None


def normalize_date(value: Any) -> Optional[str]:
    """Convert Azure date values into readable strings (e.g. '14 November 2026')."""
    if value is None:
        return None

    # Handle datetime and date objects
    if isinstance(value, (datetime, date)):
        return value.strftime("%d %B %Y").lstrip("0")

    # Handle dictionary representation
    if isinstance(value, dict):
        for k in ("value_date", "valueDate", "content", "value"):
            if k in value and value[k] is not None:
                return normalize_date(value[k])

    # Handle string representation
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None

        # Clean trailing ISO time (e.g. 2026-11-14T00:00:00Z) without breaking weekday names
        text = re.sub(
            r"T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?$",
            "",
            text,
        ).strip()

        date_formats = [
            "%Y-%m-%d",
            "%Y/%m/%d",
            "%d-%m-%Y",
            "%d/%m/%Y",
            "%m-%d-%Y",
            "%m/%d/%Y",
            "%d %B %Y",
            "%d %b %Y",
            "%B %d, %Y",
            "%b %d, %Y",
            "%d.%m.%Y",
            "%Y.%m.%d",
            "%d-%b-%Y",
            "%d-%B-%Y",
            "%Y%m%d",
        ]

        for fmt in date_formats:
            try:
                dt = datetime.strptime(text, fmt)
                return dt.strftime("%d %B %Y").lstrip("0")
            except ValueError:
                continue

        # If it doesn't match standard patterns, preserve the cleaned text
        return text

    return str(value).strip()


# ============================================================
# MONEY EXTRACTION
# ============================================================

def extract_money_amount(fields: Any, field_names: List[str]) -> Optional[float]:
    """Extract a monetary value from one of several possible fields."""
    for field_name in field_names:
        field = get_field(fields, field_name)
        if field is None:
            continue

        currency_value = getattr(field, "value_currency", None)
        if currency_value is not None:
            amount = getattr(currency_value, "amount", None)
            if amount is not None:
                try:
                    return float(amount)
                except (TypeError, ValueError):
                    pass

        raw_value = get_field_value(field)
        amount = normalize_number(raw_value)
        if amount is not None:
            return amount

    return None


# ============================================================
# TAX EXTRACTION (SUPPORTING GST, CGST, SGST, IGST & INFERRED)
# ============================================================

def extract_tax(
    fields: Any,
    subtotal: Optional[float] = None,
    total_amount: Optional[float] = None,
    items: Optional[List[InvoiceItem]] = None,
) -> Tuple[Optional[float], bool]:
    """
    Extract GST / Tax values.
    Returns: (tax_amount, is_inferred)

    Steps:
    1. Check TotalTax field.
    2. Check TaxItems array (e.g. CGST, SGST, IGST components).
    3. Check specific tax fields (CGST, SGST, IGST, GST, SalesTax).
    4. Check line-item tax sum.
    5. Fallback: if tax is missing from OCR but total_amount and subtotal exist,
       infer tax = total_amount - subtotal and mark is_inferred = True.
    """
    # 1. TotalTax field
    total_tax = extract_money_amount(
        fields,
        [
            "TotalTax",
            "TotalTaxAmount",
            "TaxTotal",
            "Tax",
            "TaxAmount",
        ],
    )

    # 2. TaxDetails / TaxItems array
    tax_items_sum = 0.0
    tax_items_found = False
    for tax_array_name in ("TaxDetails", "tax_details", "TaxItems", "tax_items"):
        tax_items_field = get_field(fields, tax_array_name)
        if not tax_items_field:
            continue
        raw_tax_items = getattr(tax_items_field, "value_array", None)
        if raw_tax_items is None:
            if isinstance(tax_items_field, (list, tuple)):
                raw_tax_items = tax_items_field
            else:
                raw_tax_items = get_field_value(tax_items_field)
        if isinstance(raw_tax_items, list):
            for t_item in raw_tax_items:
                t_obj = getattr(t_item, "value_object", None)
                if t_obj is None and isinstance(t_item, dict):
                    t_obj = t_item.get("value_object") or t_item
                if t_obj:
                    amount_field = get_object_field(
                        t_obj,
                        ["Amount", "amount", "TaxAmount", "tax_amount"],
                    )
                    amt = normalize_number(get_field_value(amount_field))
                    if amt is not None and amt > 0:
                        tax_items_sum += amt
                        tax_items_found = True
        if tax_items_found:
            break

    # 3. Component fields (CGST, SGST, IGST)
    component_sum = 0.0
    component_found = False
    for comp_name in ["CGST", "SGST", "IGST", "GST"]:
        comp_field = get_field(fields, comp_name)
        if comp_field is not None:
            amt = normalize_number(get_field_value(comp_field))
            if amt is not None and amt > 0:
                component_sum += amt
                component_found = True

    # Check explicit tax resolution (avoiding double-counting)
    if total_tax is not None and total_tax > 0:
        return round(total_tax, 2), False

    if tax_items_found and tax_items_sum > 0:
        return round(tax_items_sum, 2), False

    if component_found and component_sum > 0:
        return round(component_sum, 2), False

    # 4. Line-item tax sum (if item-level tax attributes are present)
    if items:
        item_tax_values = [
            getattr(it, "tax", None)
            for it in items
            if getattr(it, "tax", None) is not None
        ]
        if item_tax_values:
            item_tax_sum = round(sum(float(t) for t in item_tax_values), 2)
            if item_tax_sum >= 0:
                return item_tax_sum, False

    # Explicit zero tax from OCR should not fall through to infer shipping/other diffs as tax
    if total_tax is not None and total_tax == 0:
        return 0.0, False

    # 5. Infer tax from total_amount - subtotal if both are present
    if total_amount is not None and subtotal is not None:
        diff = round(total_amount - subtotal, 2)
        if diff > 0:
            return diff, True

    return None, False


def _normalize_tax_type(raw_label: Optional[str]) -> str:
    """Normalize an extracted tax label to CGST, SGST, IGST, UTGST, CESS, or OTHER."""
    if not raw_label:
        return "OTHER"
    upper = raw_label.upper()
    if "CGST" in upper:
        return "CGST"
    if "SGST" in upper:
        return "SGST"
    if "IGST" in upper:
        return "IGST"
    if "UTGST" in upper:
        return "UTGST"
    if "CESS" in upper:
        return "CESS"
    return "OTHER"


def _extract_rate_from_text(text: Optional[str]) -> Optional[float]:
    if not text:
        return None
    match = re.search(r"(\d+(?:\.\d+)?)\s*%", str(text))
    if match:
        try:
            return float(match.group(1))
        except ValueError:
            return None
    return None


def _get_field_names(fields: Any) -> List[str]:
    if not fields:
        return []
    if isinstance(fields, dict):
        return sorted(str(k) for k in fields.keys())
    return sorted(
        attr for attr in dir(fields)
        if not attr.startswith("_") and not callable(getattr(fields, attr, None))
    )


def extract_tax_breakdown_from_text(raw_text: Optional[str]) -> List[TaxBreakdownItem]:
    """
    Fallback parser for OCR text lines like:
      "CGST @ 9%  4,590.00"
      "SGST 9%: 4,590.00"
      "IGST @ 18%  22,320.00"
    """
    if not raw_text:
        return []

    pattern = re.compile(
        r"(?i)\b(CGST|SGST|IGST|UTGST|CESS)\b"
        r"[ \t]*(?:@[ \t]*)?"
        r"(?:(\d+(?:\.\d+)?)[ \t]*%?)?"
        r"[ \t]*[:\-]?[ \t]*"
        r"(?:[₹$€£¥]|INR|Rs\.?)?[ \t]*"
        r"(\d[\d,]*(?:\.\d+)?)(?![ \t]*%)"
    )

    breakdown: List[TaxBreakdownItem] = []
    for line in str(raw_text).splitlines():
        for match in pattern.finditer(line):
            tax_type = match.group(1).upper()
            rate_str = match.group(2)
            amt_str = match.group(3)

            rate = float(rate_str) if rate_str is not None else None
            amt = normalize_number(amt_str)
            if amt is None or amt <= 0:
                continue

            breakdown.append(
                TaxBreakdownItem(
                    tax_type=tax_type,
                    rate=rate,
                    amount=round(amt, 2),
                )
            )

    return breakdown


def extract_tax_breakdown(
    fields: Any,
    is_tax_inferred: bool = False,
    raw_text: Optional[str] = None,
) -> List[TaxBreakdownItem]:
    """
    Extract itemized tax breakdown (CGST, SGST, IGST, UTGST, CESS, OTHER) from Azure
    TaxDetails / TaxItems or top-level component fields, falling back to OCR text
    when Azure returns no typed breakdown. Returns [] when tax is inferred.
    """
    if is_tax_inferred:
        return []

    logger.debug(
        "Azure tax fields inspection: field_names=%s TaxDetails=%r TaxItems=%r TotalTax=%r",
        _get_field_names(fields),
        get_field(fields, "TaxDetails"),
        get_field(fields, "TaxItems"),
        get_field(fields, "TotalTax"),
    )

    breakdown: List[TaxBreakdownItem] = []

    for tax_array_name in ("TaxDetails", "tax_details", "TaxItems", "tax_items"):
        tax_items_field = get_field(fields, tax_array_name)
        if not tax_items_field:
            continue

        raw_tax_items = getattr(tax_items_field, "value_array", None)
        if raw_tax_items is None:
            if isinstance(tax_items_field, (list, tuple)):
                raw_tax_items = tax_items_field
            else:
                raw_tax_items = get_field_value(tax_items_field)
        if isinstance(raw_tax_items, list):
            for t_item in raw_tax_items:
                t_obj = getattr(t_item, "value_object", None)
                if t_obj is None and isinstance(t_item, dict):
                    t_obj = t_item.get("value_object") or t_item.get("valueObject") or t_item
                if not t_obj:
                    continue

                amount_field = get_object_field(
                    t_obj,
                    ["Amount", "amount", "TaxAmount", "tax_amount"],
                )
                amt = normalize_number(get_field_value(amount_field))
                if amt is None or amt <= 0:
                    continue

                rate_field = get_object_field(
                    t_obj,
                    ["Rate", "rate", "TaxRate", "tax_rate"],
                )
                rate = normalize_number(get_field_value(rate_field))

                type_field = get_object_field(
                    t_obj,
                    ["TaxType", "tax_type", "Type", "type", "Category", "category", "Description", "description", "Name", "name"],
                )
                raw_label = clean_text(get_field_value(type_field))
                if not raw_label:
                    raw_label = clean_text(getattr(t_item, "content", None))
                if not raw_label and isinstance(t_item, dict):
                    raw_label = clean_text(t_item.get("content"))

                if rate is None:
                    rate = _extract_rate_from_text(raw_label)

                breakdown.append(
                    TaxBreakdownItem(
                        tax_type=_normalize_tax_type(raw_label),
                        rate=rate,
                        amount=round(amt, 2),
                    )
                )

    if not breakdown:
        # Fallback to top-level CGST/SGST/IGST/UTGST/CESS fields if array fields were absent
        for comp_name in ("CGST", "SGST", "IGST", "UTGST", "CESS", "GST"):
            comp_field = get_field(fields, comp_name)
            if comp_field is not None:
                amt = normalize_number(get_field_value(comp_field))
                if amt is not None and amt > 0:
                    breakdown.append(
                        TaxBreakdownItem(
                            tax_type=comp_name if comp_name != "GST" else "OTHER",
                            rate=None,
                            amount=round(amt, 2),
                        )
                    )

    typed_types = {"CGST", "SGST", "IGST", "UTGST", "CESS"}
    has_typed_breakdown = any(item.tax_type in typed_types for item in breakdown)

    if not has_typed_breakdown and raw_text:
        text_breakdown = extract_tax_breakdown_from_text(raw_text)
        if text_breakdown:
            return text_breakdown

    return breakdown


# ============================================================
# TRANSACTION ID
# ============================================================

def extract_transaction_id(fields: Any) -> Optional[str]:
    possible_fields = [
        "InvoiceId",
        "InvoiceNumber",
        "TransactionId",
        "DocumentNumber",
        "ReceiptNumber",
    ]

    for field_name in possible_fields:
        field = get_field(fields, field_name)
        value = clean_text(get_field_value(field))
        if value:
            return value

    return None


# ============================================================
# PARTY NAME
# ============================================================

def extract_party_name(fields: Any, document_type: str = "OTHER") -> Optional[str]:
    """
    Extract the counterparty name based on document_type:
    - For SALES invoices, prioritize Customer/Recipient fields over Vendor fields.
    - For PURCHASE/EXPENSE/OTHER invoices, prioritize Vendor/Supplier fields.
    """
    doc_type = (document_type or "OTHER").strip().upper()

    candidate_fields = [
        "CustomerName",
        "BillingAddressRecipient",
        "ShippingAddressRecipient",
        "VendorName",
        "MerchantName",
        "SupplierName",
    ]
    raw_candidates = {
        field_name: get_field_value(get_field(fields, field_name))
        for field_name in candidate_fields
    }

    if doc_type == "SALES":
        possible_fields = [
            "CustomerName",
            "BillingAddressRecipient",
            "ShippingAddressRecipient",
            "VendorName",
            "MerchantName",
            "SupplierName",
        ]
    else:
        possible_fields = [
            "VendorName",
            "MerchantName",
            "SupplierName",
            "CustomerName",
            "BillingAddressRecipient",
            "ShippingAddressRecipient",
        ]

    for field_name in possible_fields:
        value = collapse_whitespace(raw_candidates.get(field_name))
        if value:
            logger.debug(
                "Party name routing: doc_type=%s chosen=%r from_field=%s reason='first non-empty in %s priority' raw_fields=%s",
                doc_type,
                value,
                field_name,
                doc_type,
                raw_candidates,
            )
            return value

    logger.debug(
        "Party name routing: doc_type=%s chosen=None reason='all candidate fields empty' raw_fields=%s",
        doc_type,
        raw_candidates,
    )
    return None


# ============================================================
# TRANSACTION DATE
# ============================================================

def extract_transaction_date(fields: Any) -> Optional[str]:
    possible_fields = [
        "InvoiceDate",
        "TransactionDate",
        "Date",
        "ReceiptDate",
    ]

    for field_name in possible_fields:
        field = get_field(fields, field_name)
        raw_val = get_field_value(field)
        value = normalize_date(raw_val)
        if value:
            return value

    return None


# ============================================================
# DUE DATE
# ============================================================

def extract_due_date(fields: Any) -> Optional[str]:
    possible_fields = [
        "DueDate",
        "PaymentDueDate",
    ]

    for field_name in possible_fields:
        field = get_field(fields, field_name)
        raw_val = get_field_value(field)
        value = normalize_date(raw_val)
        if value:
            return value

    return None


# ============================================================
# PAYMENT STATUS
# ============================================================

ALLOWED_PAYMENT_STATUSES = {"PAID", "UNPAID", "PARTIAL", "OVERDUE", "UNKNOWN"}


def normalize_payment_status(raw_value: Optional[str]) -> Optional[str]:
    """Normalize a payment status string to PAID, UNPAID, PARTIAL, OVERDUE, or UNKNOWN."""
    cleaned = collapse_whitespace(raw_value)
    if not cleaned:
        return None
    lower = cleaned.lower()
    if lower in {"partially paid", "partial", "part paid", "part-paid"}:
        return "PARTIAL"
    if lower in {"unpaid", "not paid", "pending", "due", "open"}:
        return "UNPAID"
    if lower in {"overdue", "past due"}:
        return "OVERDUE"
    if lower in {"paid", "settled"}:
        return "PAID"
    if lower == "unknown":
        return "UNKNOWN"
    return None


def extract_payment_status(
    fields: Any,
    raw_text: Optional[str] = None,
) -> Optional[str]:
    """
    Extract and normalize payment status from PaymentStatus field or full OCR text.
    Returns None if not explicitly stated (never infers from due date).
    """
    field = get_field(fields, "PaymentStatus")
    if field is not None:
        normalized = normalize_payment_status(get_field_value(field))
        if normalized:
            return normalized

    if not raw_text:
        return None

    # 1. Explicit status labels: e.g. "Payment Status: Unpaid", "Status: Partially Paid"
    label_match = re.search(
        r"\b(?:payment\s*status|status)\s*[:\-]\s*"
        r"(partially\s+paid|part[\s\-]?paid|unpaid|not\s+paid|pending|overdue|past\s+due|paid|partial|unknown)\b",
        raw_text,
        flags=re.IGNORECASE,
    )
    if label_match:
        normalized = normalize_payment_status(label_match.group(1))
        if normalized:
            return normalized

    # 2. Zero amount/balance due: e.g. "Amount Due: 0", "Balance Due: ₹0.00"
    zero_due_match = re.search(
        r"\b(?:amount\s*due|balance\s*due)\s*[:\-]?\s*(?:[₹$€£¥]|inr|rs\.?|usd|eur|gbp)?\s*0+(?:\.0+)?(?:\s|$|[^\d.])",
        raw_text,
        flags=re.IGNORECASE,
    )
    if zero_due_match:
        return "PAID"

    # 3. Standalone "PAID" stamp (excluding "Amount Paid", "Partially Paid", "Not Paid", etc.)
    excluded_prev_words = {"partially", "part", "not", "amount", "total", "balance", "tax", "gst"}
    for match in re.finditer(r"\bPAID\b", raw_text, flags=re.IGNORECASE):
        prefix = raw_text[:match.start()].rstrip()
        prev_word_match = re.search(r"([A-Za-z]+)\s*$", prefix)
        prev_word = prev_word_match.group(1).lower() if prev_word_match else ""
        if prev_word not in excluded_prev_words:
            return "PAID"

    return None


# ============================================================
# CURRENCY
# ============================================================

def extract_currency_code(fields: Any) -> str:
    possible_fields = [
        "InvoiceTotal",
        "CurrencyCode",
        "Currency",
        "InvoiceCurrency",
    ]

    for field_name in possible_fields:
        field = get_field(fields, field_name)
        if field is None:
            continue

        currency = getattr(field, "value_currency", None)
        if currency is not None:
            code = getattr(currency, "currency_code", None)
            if code:
                return str(code)

        if isinstance(field, dict) and "currency_code" in field:
            return str(field["currency_code"])

        value = get_field_value(field)
        if isinstance(value, str):
            val_clean = value.strip().upper()
            if re.fullmatch(r"[A-Z]{3}", val_clean):
                return val_clean

    return "INR"


# ============================================================
# LINE ITEM OBJECT HELPER
# ============================================================

def get_object_field(item_object: Any, possible_names: List[str]) -> Any:
    """Get a field from one invoice line-item object or dictionary."""
    if item_object is None:
        return None

    for name in possible_names:
        if isinstance(item_object, dict):
            if name in item_object:
                return item_object[name]
            for k, v in item_object.items():
                if k.lower() == name.lower():
                    return v

        try:
            val = getattr(item_object, name, None)
            if val is not None:
                return val
        except Exception:
            pass

    return None


# ============================================================
# LINE ITEM EXTRACTION
# ============================================================

def extract_line_items(fields: Any) -> List[InvoiceItem]:
    """
    Extract every invoice line independently directly from Azure Document Intelligence.
    Preserves original descriptions, quantities, unit prices, and amounts.
    Never invents, substitutes, or hallucinates products.
    """
    items = []

    items_field = get_field(fields, "Items")
    if items_field is None:
        items_field = get_field(fields, "items") or get_field(fields, "InvoiceItems")

    if items_field is None:
        return items

    raw_items = getattr(items_field, "value_array", None)
    if raw_items is None:
        if isinstance(items_field, (list, tuple)):
            raw_items = items_field
        else:
            raw_items = get_field_value(items_field)

    if not raw_items or not isinstance(raw_items, list):
        return items

    for raw_item in raw_items:
        try:
            item_object = getattr(raw_item, "value_object", None)
            if item_object is None and isinstance(raw_item, dict):
                item_object = (
                    raw_item.get("value_object")
                    or raw_item.get("valueObject")
                    or raw_item
                )

            if not item_object:
                continue

            # ------------------------------------------------
            # DESCRIPTION
            # ------------------------------------------------
            description_field = get_object_field(
                item_object,
                [
                    "Description",
                    "description",
                    "ProductDescription",
                    "ItemDescription",
                    "Name",
                    "Title",
                    "Item",
                ],
            )
            raw_desc = get_field_value(description_field)
            if raw_desc is None and isinstance(description_field, str):
                raw_desc = description_field
            description = clean_text(raw_desc)

            # ------------------------------------------------
            # QUANTITY
            # ------------------------------------------------
            quantity_field = get_object_field(
                item_object,
                [
                    "Quantity",
                    "quantity",
                    "Qty",
                    "qty",
                    "Units",
                    "Count",
                ],
            )
            raw_qty = get_field_value(quantity_field)
            quantity = normalize_number(
                raw_qty if raw_qty is not None else quantity_field
            )

            # ------------------------------------------------
            # UNIT PRICE
            # ------------------------------------------------
            unit_price_field = get_object_field(
                item_object,
                [
                    "UnitPrice",
                    "unit_price",
                    "Unit Price",
                    "Price",
                    "Rate",
                    "unitPrice",
                ],
            )
            raw_price = get_field_value(unit_price_field)
            unit_price = normalize_number(
                raw_price if raw_price is not None else unit_price_field
            )

            # ------------------------------------------------
            # AMOUNT
            # ------------------------------------------------
            amount_field = get_object_field(
                item_object,
                [
                    "Amount",
                    "amount",
                    "LineTotal",
                    "LineAmount",
                    "Total",
                    "lineTotal",
                    "lineAmount",
                ],
            )
            raw_amt = get_field_value(amount_field)
            amount = normalize_number(
                raw_amt if raw_amt is not None else amount_field
            )

            # ------------------------------------------------
            # MATHEMATICAL RECONCILIATION FALLBACK
            # ------------------------------------------------
            if amount is None and quantity is not None and unit_price is not None:
                amount = round(quantity * unit_price, 2)
            elif unit_price is None and amount is not None and quantity is not None and quantity > 0:
                unit_price = round(amount / quantity, 2)

            # ------------------------------------------------
            # IGNORE COMPLETELY EMPTY ROWS
            # ------------------------------------------------
            if (
                description is None
                and quantity is None
                and unit_price is None
                and amount is None
            ):
                continue

            item = InvoiceItem(
                description=description or "Unnamed item",
                quantity=quantity,
                unit_price=unit_price,
                amount=amount,
                raw_ocr_amount=amount,
                is_inconsistent=False,
            )
            items.append(item)

        except Exception as error:
            print(f"Error extracting line item: {error}")

    return items


# ============================================================
# LINE ITEM RECONCILIATION
# ============================================================

def _currency_symbol(currency: Optional[str]) -> str:
    code = (currency or "INR").strip().upper()
    symbols = {
        "INR": "₹",
        "USD": "$",
        "EUR": "€",
        "GBP": "£",
        "JPY": "¥",
    }
    return symbols.get(code, f"{code} ")


def reconcile_line_items(
    items: List[InvoiceItem],
    subtotal: Optional[float] = None,
    currency: Optional[str] = "INR",
) -> List[InvoiceItem]:
    """
    Reconciles each line item's amount with unit pricing, quantity, and invoice subtotal.
    Detects and corrects OCR anomalies (e.g. OCR misreading currency symbols or column
    borders as leading digits, such as 160,000 instead of 60,000).
    Flags any discrepancies so inconsistent values are never silently presented as correct.
    """
    if not items:
        return items

    sym = _currency_symbol(currency)
    # Snapshot initial amounts so in-place corrections don't skew sum_others for subsequent lines
    initial_amounts: List[float] = [
        (
            it.amount
            if it.amount is not None
            else (
                round(it.quantity * it.unit_price, 2)
                if (it.quantity is not None and it.unit_price is not None)
                else 0.0
            )
        )
        for it in items
    ]

    for i, item in enumerate(items):
        raw_amt = item.amount
        item.raw_ocr_amount = raw_amt
        qty = item.quantity
        price = item.unit_price

        calc_amt = (
            round(qty * price, 2)
            if (qty is not None and price is not None)
            else None
        )

        if raw_amt is None:
            if calc_amt is not None:
                item.amount = calc_amt
            continue

        if calc_amt is not None:
            if abs(raw_amt - calc_amt) < 0.01:
                # Internally consistent
                item.is_inconsistent = False
            else:
                # Discrepancy between raw OCR amount and quantity * unit_price
                if subtotal is not None:
                    sum_others = round(
                        sum(
                            amt
                            for j, amt in enumerate(initial_amounts)
                            if j != i
                        ),
                        2,
                    )

                    remainder = round(subtotal - sum_others, 2)

                    if abs(remainder - calc_amt) < 0.01:
                        # Quantity * price exactly matches the remaining invoice subtotal.
                        item.amount = calc_amt
                        item.is_inconsistent = True
                        item.inconsistency_note = (
                            f"OCR extracted amount {sym}{raw_amt:,.2f}; reconciled to actual invoice value "
                            f"{sym}{calc_amt:,.2f} based on quantity ({qty:g}) × unit price ({sym}{price:,.2f}) "
                            f"matching invoice subtotal ({sym}{subtotal:,.2f})."
                        )
                    elif abs(remainder - raw_amt) < 0.01:
                        # The raw amount matches subtotal, but differs from qty * price (e.g. discount)
                        item.amount = raw_amt
                        item.is_inconsistent = True
                        diff = round(calc_amt - raw_amt, 2)
                        item.inconsistency_note = (
                            f"Line item amount {sym}{raw_amt:,.2f} matches subtotal, but differs from "
                            f"quantity ({qty:g}) × unit price ({sym}{price:,.2f}) by {sym}{diff:,.2f} (item discount or adjustment)."
                        )
                    else:
                        item.is_inconsistent = True
                        item.inconsistency_note = (
                            f"Line item amount {sym}{raw_amt:,.2f} is inconsistent with quantity ({qty:g}) × "
                            f"unit price ({sym}{price:,.2f}) = {sym}{calc_amt:,.2f} and subtotal remainder {sym}{remainder:,.2f}."
                        )
                        if abs(subtotal - (sum_others + calc_amt)) < abs(subtotal - (sum_others + raw_amt)):
                            item.amount = calc_amt
                else:
                    item.is_inconsistent = True
                    item.inconsistency_note = (
                        f"Line item amount {sym}{raw_amt:,.2f} differs from quantity ({qty:g}) × "
                        f"unit price ({sym}{price:,.2f}) = {sym}{calc_amt:,.2f}."
                    )

    return items


# ============================================================
# MAIN EXTRACTION FUNCTION
# ============================================================

def extract_invoice_from_fields(
    fields: Any,
    client_doc_type: str = "OTHER",
    raw_text: Optional[str] = None,
) -> BusinessDocument:
    """Build a BusinessDocument model directly from Azure DI fields."""
    transaction_id = extract_transaction_id(fields)
    party_name = collapse_whitespace(extract_party_name(fields, document_type=client_doc_type))
    transaction_date = extract_transaction_date(fields)
    due_date = extract_due_date(fields)
    currency = extract_currency_code(fields)
    payment_status = extract_payment_status(fields, raw_text=raw_text)

    # Line items (raw extracted)
    items = extract_line_items(fields)

    # Subtotal
    subtotal = extract_money_amount(
        fields,
        [
            "SubTotal",
            "Subtotal",
            "SubTotalAmount",
            "NetTotal",
        ],
    )

    # Reconcile line items with unit pricing and subtotal
    items = reconcile_line_items(items, subtotal=subtotal, currency=currency)

    if subtotal is None and items:
        valid_amounts = [it.amount for it in items if it.amount is not None]
        if valid_amounts:
            subtotal = round(sum(valid_amounts), 2)

    # Total Amount
    total_amount = extract_money_amount(
        fields,
        [
            "InvoiceTotal",
            "Total",
            "GrandTotal",
            "GrossAmount",
        ],
    )

    # Tax & Inferred Flag
    tax, is_tax_inferred = extract_tax(
        fields=fields,
        subtotal=subtotal,
        total_amount=total_amount,
        items=items,
    )
    tax_breakdown = extract_tax_breakdown(
        fields,
        is_tax_inferred=is_tax_inferred,
        raw_text=raw_text,
    )
    breakdown_mismatch = False
    if tax_breakdown and tax is not None:
        breakdown_sum = round(sum(item.amount for item in tax_breakdown), 2)
        if abs(breakdown_sum - round(tax, 2)) > 0.01:
            breakdown_mismatch = True
            logger.warning(
                "Tax breakdown sum (%.2f) does not match extracted total tax (%.2f) for transaction_id=%s",
                breakdown_sum,
                tax,
                transaction_id,
            )

    # If total_amount is missing but subtotal and tax are known:
    if total_amount is None and subtotal is not None:
        total_amount = round(subtotal + (tax or 0.0), 2)

    return BusinessDocument(
        transaction_id=transaction_id,
        document_type=client_doc_type,
        party_name=party_name,
        transaction_date=transaction_date,
        due_date=due_date,
        subtotal=subtotal,
        tax=tax,
        is_tax_inferred=is_tax_inferred,
        tax_breakdown=tax_breakdown,
        breakdown_mismatch=breakdown_mismatch,
        total_amount=total_amount,
        currency=currency,
        payment_status=payment_status,
        items=items,
    )


def extract_invoice(file_path: str, document_type: str = "OTHER") -> BusinessDocument:
    """
    Extract structured invoice information using Azure Document Intelligence.
    """
    client = get_document_client()

    with open(file_path, "rb") as file:
        poller = client.begin_analyze_document(
            "prebuilt-invoice",
            body=file,
        )

    result = poller.result()
    if not result.documents:
        raise ValueError("Document Intelligence did not detect an invoice.")

    analyzed_document = result.documents[0]
    fields = analyzed_document.fields
    raw_text = getattr(result, "content", None)

    return extract_invoice_from_fields(
        fields,
        client_doc_type=document_type,
        raw_text=raw_text,
    )
