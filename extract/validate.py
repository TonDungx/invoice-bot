"""The invoice schema and the arithmetic checks. The LLM only reads; this file decides."""
from datetime import date
from decimal import Decimal
from typing import Annotated

from pydantic import AfterValidator, BaseModel


def storable(text: str) -> str:
    """PostgreSQL cannot store NUL or half of a surrogate pair."""
    if "\0" in text or any("\ud800" <= c <= "\udfff" for c in text):
        raise ValueError("contains a character that cannot be stored")
    return text


def plausible(number: Decimal) -> Decimal:
    if number.adjusted() >= 12 or number.as_tuple().exponent < -10:  # abs() itself overflows on 1e9999999
        raise ValueError("number is out of range")
    return number


Text = Annotated[str, AfterValidator(storable)]
Number = Annotated[Decimal, AfterValidator(plausible)]


class Line(BaseModel):
    description: Text
    quantity: Number
    unit_price: Number
    amount: Number


class Invoice(BaseModel):
    vendor_name: Text
    vendor_tax_id: Text
    invoice_no: Text
    issue_date: date
    currency: Text
    lines: list[Line]
    subtotal: Number
    tax: Number
    total: Number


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
