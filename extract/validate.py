"""The invoice schema and the arithmetic checks. The LLM only reads; this file decides."""
from datetime import date
from decimal import Decimal

from pydantic import BaseModel


class Line(BaseModel):
    description: str
    quantity: Decimal
    unit_price: Decimal
    amount: Decimal


class Invoice(BaseModel):
    vendor_name: str
    vendor_tax_id: str
    invoice_no: str
    issue_date: date
    currency: str
    lines: list[Line]
    subtotal: Decimal
    tax: Decimal
    total: Decimal


def problems(inv: Invoice, today: date, tolerance: Decimal = Decimal("0.01")) -> list[str]:
    """Return the reasons a person must look at this invoice. Empty list means it passed."""
    out = []
    for i, line in enumerate(inv.lines, 1):
        if abs(line.quantity * line.unit_price - line.amount) > tolerance:
            out.append(f"line {i}: quantity x price != amount")
    if abs(sum((l.amount for l in inv.lines), Decimal(0)) - inv.subtotal) > tolerance:
        out.append("lines do not add up to subtotal")
    if abs(inv.subtotal + inv.tax - inv.total) > tolerance:
        out.append("subtotal + tax != total")
    if inv.issue_date > today:
        out.append("issue date is in the future")
    if inv.issue_date.year < today.year - 10:
        out.append("issue date is more than 10 years old")
    # An all-zero or empty answer adds up perfectly, so arithmetic alone would pass it.
    if not inv.lines:
        out.append("no line items")
    if inv.total == 0:
        out.append("total is zero")
    for field in ("vendor_name", "vendor_tax_id", "invoice_no", "currency"):
        if not getattr(inv, field).strip():
            out.append(f"missing {field}")
    return out
