from collections import defaultdict
from typing import List, Any, Dict


def _doc_type(doc: Any) -> str:
    return (getattr(doc, "document_type", None) or "").upper()


def _doc_currency(doc: Any) -> str:
    return (getattr(doc, "currency", None) or "INR").strip().upper() or "INR"


def calculate_revenue(documents: List[Any]) -> float:
    """Sum of total_amount for all SALES invoices."""
    return round(
        sum(
            (doc.total_amount or 0.0)
            for doc in documents
            if _doc_type(doc) == "SALES"
        ),
        2,
    )


def calculate_purchases(documents: List[Any]) -> float:
    """Sum of total_amount for all PURCHASE invoices."""
    return round(
        sum(
            (doc.total_amount or 0.0)
            for doc in documents
            if _doc_type(doc) == "PURCHASE"
        ),
        2,
    )


def calculate_expenses(documents: List[Any]) -> float:
    """Sum of total_amount for all EXPENSE invoices."""
    return round(
        sum(
            (doc.total_amount or 0.0)
            for doc in documents
            if _doc_type(doc) == "EXPENSE"
        ),
        2,
    )


def calculate_sales_subtotal(documents: List[Any]) -> float:
    """Sum of subtotal for all SALES invoices."""
    return round(
        sum(
            (doc.subtotal or 0.0)
            for doc in documents
            if _doc_type(doc) == "SALES"
        ),
        2,
    )


def calculate_purchase_subtotal(documents: List[Any]) -> float:
    """Sum of subtotal for all PURCHASE invoices."""
    return round(
        sum(
            (doc.subtotal or 0.0)
            for doc in documents
            if _doc_type(doc) == "PURCHASE"
        ),
        2,
    )


def calculate_net_balance(documents: List[Any]) -> float:
    """Net Balance = Total Sales - Total Purchases."""
    revenue = calculate_revenue(documents)
    purchases = calculate_purchases(documents)
    return round(revenue - purchases, 2)


def calculate_estimated_profit(documents: List[Any]) -> float:
    """Estimated Profit = Revenue - Purchases - Expenses."""
    revenue = calculate_revenue(documents)
    purchases = calculate_purchases(documents)
    expenses = calculate_expenses(documents)
    return round(revenue - purchases - expenses, 2)


def calculate_sales_tax(documents: List[Any]) -> float:
    """Total Sales Tax = Sum of SALES tax values."""
    return round(
        sum(
            (doc.tax or 0.0)
            for doc in documents
            if _doc_type(doc) == "SALES"
            and getattr(doc, "tax", None) is not None
        ),
        2,
    )


def calculate_purchase_tax(documents: List[Any]) -> float:
    """Total Purchase Tax = Sum of PURCHASE tax values."""
    return round(
        sum(
            (doc.tax or 0.0)
            for doc in documents
            if _doc_type(doc) == "PURCHASE"
            and getattr(doc, "tax", None) is not None
        ),
        2,
    )


def calculate_total_tax(documents: List[Any]) -> float:
    """Combined GST = Sales Tax + Purchase Tax."""
    sales_tax = calculate_sales_tax(documents)
    purchase_tax = calculate_purchase_tax(documents)
    return round(sales_tax + purchase_tax, 2)


def calculate_net_tax(documents: List[Any]) -> float:
    """Net GST Payable = Sales Tax Collected - Purchase Tax Paid."""
    return round(
        calculate_sales_tax(documents) - calculate_purchase_tax(documents),
        2,
    )


def calculate_tax_breakdown(documents: List[Any]) -> Dict[str, Dict[str, float]]:
    """
    Aggregate itemized tax breakdown by tax_type (CGST, SGST, IGST, OTHER),
    split into collected_on_sales, paid_on_purchases, and total_by_type.
    """
    collected_on_sales: Dict[str, float] = defaultdict(float)
    paid_on_purchases: Dict[str, float] = defaultdict(float)
    total_by_type: Dict[str, float] = defaultdict(float)

    for doc in documents:
        doc_type = _doc_type(doc)
        items = getattr(doc, "tax_breakdown", None) or []
        for entry in items:
            if isinstance(entry, dict):
                tax_type = (entry.get("tax_type") or "OTHER").upper()
                amount = entry.get("amount") or 0.0
            else:
                tax_type = (getattr(entry, "tax_type", None) or "OTHER").upper()
                amount = getattr(entry, "amount", None) or 0.0

            amt = float(amount)
            total_by_type[tax_type] += amt
            if doc_type == "SALES":
                collected_on_sales[tax_type] += amt
            elif doc_type == "PURCHASE":
                paid_on_purchases[tax_type] += amt

    return {
        "collected_on_sales": {k: round(v, 2) for k, v in sorted(collected_on_sales.items())},
        "paid_on_purchases": {k: round(v, 2) for k, v in sorted(paid_on_purchases.items())},
        "total_by_type": {k: round(v, 2) for k, v in sorted(total_by_type.items())},
    }


def calculate_currency_breakdown(documents: List[Any]) -> Dict[str, Dict[str, Any]]:
    """Group financial summary metrics by invoice currency."""
    grouped: Dict[str, List[Any]] = defaultdict(list)
    for doc in documents:
        grouped[_doc_currency(doc)].append(doc)

    breakdown: Dict[str, Dict[str, Any]] = {}
    for currency, docs in sorted(grouped.items()):
        breakdown[currency] = {
            "document_count": len(docs),
            "revenue": calculate_revenue(docs),
            "purchases": calculate_purchases(docs),
            "expenses": calculate_expenses(docs),
            "net_balance": calculate_net_balance(docs),
            "estimated_profit": calculate_estimated_profit(docs),
            "sales_subtotal": calculate_sales_subtotal(docs),
            "purchase_subtotal": calculate_purchase_subtotal(docs),
            "sales_tax": calculate_sales_tax(docs),
            "purchase_tax": calculate_purchase_tax(docs),
            "total_tax": calculate_total_tax(docs),
            "net_tax": calculate_net_tax(docs),
            "tax_breakdown": calculate_tax_breakdown(docs),
        }
    return breakdown
