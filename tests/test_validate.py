from datetime import date
from decimal import Decimal

import pytest

from extract.llm import not_printed, parse, read_date, read_number
from extract.validate import problems

TODAY = date(2026, 6, 1)


def test_correct_invoice_has_no_reasons(invoice):
    assert problems(invoice, TODAY) == []


def test_wrong_total(invoice):
    invoice.total += 10
    assert problems(invoice, TODAY) == ["subtotal + tax != total"]


def test_wrong_line(invoice):
    invoice.lines[1].quantity = Decimal(3)
    assert problems(invoice, TODAY) == ["line 2: quantity x price != amount"]


def test_wrong_line_sum(invoice):
    invoice.lines[0].amount = invoice.lines[0].unit_price = Decimal(30)
    invoice.lines[0].quantity = Decimal(1)
    assert problems(invoice, TODAY) == ["lines do not add up to subtotal"]


def test_future_date(invoice):
    assert problems(invoice, date(2026, 2, 28)) == ["issue date is in the future"]
    assert problems(invoice, invoice.issue_date) == []


def test_tolerance_is_one_cent(invoice):
    invoice.total += Decimal("0.01")
    assert problems(invoice, TODAY) == []
    invoice.total += Decimal("0.01")
    assert problems(invoice, TODAY) == ["subtotal + tax != total"]


def test_all_zero_invoice_does_not_pass(invoice):
    empty = invoice.model_copy(update={"lines": [], "subtotal": Decimal(0), "tax": Decimal(0), "total": Decimal(0)})
    assert problems(empty, TODAY) == ["no line items", "total is zero"]


def test_missing_text_fields(invoice):
    invoice.vendor_tax_id = " "
    assert problems(invoice, TODAY) == ["missing vendor_tax_id"]


def test_misread_year(invoice):
    invoice.issue_date = date(1003, 2, 20)  # what the scan model made of 10.03.2026
    assert problems(invoice, TODAY) == ["issue date is more than 10 years old"]


@pytest.mark.parametrize("text", ["2026-02-03", "03.02.2026", "3 Feb 2026", "February 03, 2026"])
def test_read_date(text):
    assert read_date(text) == "2026-02-03"


def test_ambiguous_date_is_refused():
    with pytest.raises(ValueError):
        read_date("03/02/2026")


@pytest.mark.parametrize("text, number", [
    ("1.465,28", "1465.28"), ("1,465.28", "1465.28"), ("$361.02", "361.02"), ("5,5", "5.5"), ("1,465", "1465"),
    ("0.125", "0.125"), ("1.234.567", "1234567"), ("1,234,567.8", "1234567.8"), ("-9.00", "-9.00"), ("33", "33")])
def test_read_number(text, number):
    assert read_number(text) == number


def test_values_that_are_not_in_the_pdf_are_reported(invoice, make_pdf):
    pdf = make_pdf()
    assert not_printed(invoice, pdf) == []
    # Seen with qwen2.5:7b: every amount times 1000 adds up, so only this check catches it.
    for line in invoice.lines:
        line.unit_price *= 1000
        line.amount *= 1000
    invoice.subtotal, invoice.tax, invoice.total = invoice.subtotal * 1000, invoice.tax * 1000, invoice.total * 1000
    assert problems(invoice, TODAY) == []
    assert any(r.startswith("total:") for r in not_printed(invoice, pdf))


def test_invented_invoice_number_is_reported(invoice, make_pdf):
    pdf = make_pdf()
    invoice.invoice_no = "INV-999"
    assert not_printed(invoice, pdf) == ["invoice no is not printed in the document"]


def test_bad_model_output_is_an_error():
    for content in ('{"lines": [', '{"lines": []}', '[]', '{"lines": null}'):
        with pytest.raises((ValueError, KeyError, TypeError)):
            parse(content)
