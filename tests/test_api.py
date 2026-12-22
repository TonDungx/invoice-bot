import csv
import io
import json
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from api import store
from api.main import app


@pytest.fixture
def client(db):
    with TestClient(app) as c:
        yield c


def post(client, i, action, **body):
    """Approve or reject the current version."""
    return client.post(f"/api/invoices/{i}/{action}", json=body or None, headers=current(client, i))


def current(client, i):
    return {"If-Match": client.get(f"/api/invoices/{i}").json()["version"]}


def ids(client):
    return [row["id"] for row in client.get("/api/invoices").json()]


def test_same_file_twice_makes_one_row(db, invoice, make_pdf):
    pdf = make_pdf()
    assert store.add(db, pdf, invoice) == "ready"
    assert store.add(db, pdf, invoice) is None
    assert db.execute("select count(*) as n from invoices").fetchone()["n"] == 1


def test_second_approval_of_the_same_invoice_number_is_blocked(client, db, invoice, make_pdf):
    store.add(db, make_pdf(), invoice)
    store.add(db, make_pdf("second copy, different file"), invoice)
    second, first = ids(client)
    assert post(client, first, "approve", approved_by="Ann").status_code == 200
    blocked = post(client, second, "approve", approved_by="Ann")
    assert blocked.status_code == 409
    row = client.get(f"/api/invoices/{second}").json()
    assert row["status"] == "needs_review" and row["reasons"] == [f"same vendor and invoice number as record {first}"]
    # Rejecting the first one frees the number.
    post(client, first, "reject")
    assert post(client, second, "approve", approved_by="Ann").status_code == 200


def test_approval_needs_a_name(client, db, invoice, make_pdf):
    store.add(db, make_pdf(), invoice)
    assert post(client, ids(client)[0], "approve", approved_by="  ").status_code == 422


def test_unreadable_document_waits_for_a_person(client, db, invoice, make_pdf):
    assert store.add(db, make_pdf(), None, "damaged PDF") == "needs_review"
    i = ids(client)[0]
    assert post(client, i, "approve", approved_by="Ann").status_code == 422
    fixed = client.put(f"/api/invoices/{i}", json=invoice.model_dump(mode="json"), headers=current(client, i))
    assert fixed.json() == {"status": "ready", "reasons": []}
    assert post(client, i, "approve", approved_by="Ann").status_code == 200
    assert client.put(f"/api/invoices/{i}", json=invoice.model_dump(mode="json"), headers=current(client, i)).status_code == 409


def test_correction_is_checked_again(client, db, invoice, make_pdf):
    store.add(db, make_pdf(), invoice)
    wrong = invoice.model_dump(mode="json") | {"total": "1"}
    i = ids(client)[0]
    assert client.put(f"/api/invoices/{i}", json=wrong, headers=current(client, i)).json() == {"status": "needs_review", "reasons": ["subtotal + tax != total"]}


def test_own_tax_id_as_vendor_goes_to_review(db, invoice, make_pdf, monkeypatch):
    monkeypatch.setenv("BUYER_TAX_ID", "99-0000001")
    invoice.vendor_tax_id = "99-0000001"
    assert store.add(db, make_pdf(), invoice) == "needs_review"


def test_pdf_and_page_image(client, db, invoice, make_pdf):
    store.add(db, make_pdf(), invoice)
    i = ids(client)[0]
    assert client.get(f"/api/invoices/{i}").json()["pages"] == 1
    assert client.get(f"/api/invoices/{i}/pdf").content.startswith(b"%PDF")
    assert client.get(f"/api/invoices/{i}/pages/1.png").content.startswith(b"\x89PNG")
    assert client.get(f"/api/invoices/{i}/pages/9.png").status_code == 404
    assert client.get("/api/invoices/999999").status_code == 404


def test_csv_escapes_formulas_only_in_text_columns(client, db, invoice, make_pdf):
    for n, name in enumerate(["=HYPERLINK(1)", "+1", "-1", "@x", " =1+1", "Plain, \"quoted\""]):
        inv = invoice.model_copy(update={"vendor_name": name, "invoice_no": f"N{n}", "total": Decimal(-5)})
        store.add(db, make_pdf(name), inv)
    for i in ids(client):
        post(client, i, "approve", approved_by="=Ann")
    body = client.get("/api/export.csv").content
    assert body.startswith(b"\xef\xbb\xbf")
    rows = list(csv.DictReader(io.StringIO(body.decode("utf-8-sig"))))
    assert [r["vendor_name"] for r in rows] == ["'=HYPERLINK(1)", "'+1", "'-1", "'@x", "' =1+1", 'Plain, "quoted"']
    assert rows[0]["approved_by"] == "'=Ann"
    assert rows[0]["total"] == "-5"  # a number stays a number


def test_csv_leaves_out_what_is_not_approved(client, db, invoice, make_pdf):
    store.add(db, make_pdf(), invoice)
    assert list(csv.DictReader(io.StringIO(client.get("/api/export.csv").content.decode("utf-8-sig")))) == []


@pytest.mark.parametrize("tax_id, number", [("t-1", "inv-1"), ("T 1", "INV 1"), ("T1", "INV/1")])
def test_other_spelling_of_the_same_number_goes_to_review(db, invoice, make_pdf, tax_id, number):
    store.add(db, make_pdf(), invoice)
    twin = invoice.model_copy(update={"vendor_tax_id": tax_id, "invoice_no": number})
    changed = make_pdf("other file", vendor_tax_id=tax_id, invoice_no=number)
    assert store.add(db, changed, twin) == "needs_review"
    assert "same vendor and invoice number" in db.execute("select reasons from invoices order by id desc").fetchone()["reasons"][0]


def test_old_screen_cannot_change_a_newer_version(client, db, invoice, make_pdf):
    store.add(db, make_pdf(), invoice)
    i = ids(client)[0]
    old = current(client, i)
    body = invoice.model_dump(mode="json")
    assert client.put(f"/api/invoices/{i}", json=body | {"vendor_name": "Fixed by Ann"}, headers=old).status_code == 200
    # Bob still has the first version open.
    assert client.put(f"/api/invoices/{i}", json=body, headers=old).status_code == 409
    assert client.post(f"/api/invoices/{i}/approve", json={"approved_by": "Bob"}, headers=old).status_code == 409
    assert client.post(f"/api/invoices/{i}/reject", headers=old).status_code == 409
    row = client.get(f"/api/invoices/{i}").json()
    assert (row["status"], row["data"]["vendor_name"]) == ("ready", "Fixed by Ann")
    # An approved invoice keeps the name of the first approver.
    assert post(client, i, "approve", approved_by="Ann").status_code == 200
    assert post(client, i, "approve", approved_by="Bob").status_code == 409
    assert client.get(f"/api/invoices/{i}").json()["approved_by"] == "Ann"


def test_other_website_cannot_reject(client, db, invoice, make_pdf):
    """A form on another site can send this POST. It cannot send the If-Match header."""
    store.add(db, make_pdf(), invoice)
    i = ids(client)[0]
    assert client.post(f"/api/invoices/{i}/reject", headers={"Origin": "https://evil.example"}).status_code == 422
    assert client.get(f"/api/invoices/{i}").json()["status"] == "ready"
    preflight = client.options(f"/api/invoices/{i}/reject", headers={
        "Origin": "https://evil.example", "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "if-match"})
    assert "access-control-allow-origin" not in preflight.headers


@pytest.mark.parametrize("field, value", [
    ("vendor_name", '"a\\u0000b"'), ("invoice_no", '"\\ud800"'), ("total", "1e9999999"), ("total", '"1e9999999"'),
    ("total", '"NaN"'), ("total", '"1e-9999999"'), ("tax", '"0e9999999"')])
def test_values_that_cannot_be_stored_are_refused(client, db, invoice, make_pdf, field, value):
    store.add(db, make_pdf(), invoice)
    i = ids(client)[0]
    body = invoice.model_dump(mode="json") | {field: "@@"}
    raw = json.dumps(body).replace('"@@"', value)
    answer = client.put(f"/api/invoices/{i}", content=raw, headers=current(client, i) | {"content-type": "application/json"})
    assert answer.status_code == 422
    assert field in answer.json()["detail"][0]["loc"]


def test_reviewer_name_with_nul_is_refused(client, db, invoice, make_pdf):
    store.add(db, make_pdf(), invoice)
    assert post(client, ids(client)[0], "approve", approved_by="An\0n").status_code == 422
