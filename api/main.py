"""Review API. Local demo: no login, so keep it on 127.0.0.1."""
from contextlib import asynccontextmanager
from typing import Annotated, Literal

import psycopg
from dotenv import load_dotenv
from fastapi import FastAPI, Header, HTTPException, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import AfterValidator, BaseModel, StringConstraints, ValidationError
import pypdfium2

from api import store
from extract.llm import page_png
from extract.validate import Invoice, storable

load_dotenv()


@asynccontextmanager
async def lifespan(app):
    store.init()
    yield


app = FastAPI(title="Invoice bot (demo)", lifespan=lifespan)
Status = Literal["ready", "needs_review", "approved", "rejected"]


class Approval(BaseModel):
    approved_by: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80), AfterValidator(storable)]


# xmin is PostgreSQL's own row version: it changes with every update. The header is required, and a
# page on another site cannot send it without a CORS preflight, which this API never allows.
Version = Annotated[str, Header(alias="If-Match")]


def find(db, invoice_id: int):
    row = db.execute("select *, xmin::text as version from invoices where id = %s", (invoice_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Invoice not found")
    return row


def lock(db, invoice_id: int, version: str):
    """Lock the row for a change, unless it changed after the person opened it."""
    db.execute("select 1 from invoices where id = %s for update", (invoice_id,))
    row = find(db, invoice_id)
    if row["version"] != version:
        raise HTTPException(409, "Someone changed this invoice after you opened it")
    return row


@app.exception_handler(RequestValidationError)
def invalid(request, exc):
    # Without the input: it can hold characters that cannot be sent back as JSON.
    return JSONResponse({"detail": [{"loc": e["loc"], "msg": e["msg"]} for e in exc.errors()]}, 422)


@app.get("/api/health")
def health():
    return {"ok": True}


@app.get("/api/invoices")
def list_invoices():
    # Returns every row. With thousands of invoices this needs paging.
    with store.connect() as db:
        return db.execute(
            """select id, xmin::text as version, status, reasons, invoice_no, data->>'vendor_name' as vendor_name, data->>'total' as total,
                      data->>'currency' as currency, data->>'issue_date' as issue_date
               from invoices order by id desc""").fetchall()


@app.get("/api/export.csv")
def export(status: Status = "approved"):
    with store.connect() as db:
        body = store.csv_text(db, [status])
    # The BOM makes Excel read UTF-8.
    return Response(b"\xef\xbb\xbf" + body.encode(), media_type="text/csv",
                    headers={"content-disposition": f'attachment; filename="invoices-{status}.csv"'})


@app.get("/api/invoices/{invoice_id}")
def get_invoice(invoice_id: int):
    with store.connect() as db:
        row = find(db, invoice_id)
    try:
        row["pages"] = len(pypdfium2.PdfDocument(store.pdf_path(row["file_sha256"])))
    except (pypdfium2.PdfiumError, FileNotFoundError):
        row["pages"] = 0
    return row


def pdf_bytes(invoice_id: int) -> bytes:
    with store.connect() as db:
        path = store.pdf_path(find(db, invoice_id)["file_sha256"])
    if not path.is_file():
        raise HTTPException(404, "PDF file is missing")
    return path.read_bytes()


@app.get("/api/invoices/{invoice_id}/pdf")
def get_pdf(invoice_id: int):
    return Response(pdf_bytes(invoice_id), media_type="application/pdf")


@app.get("/api/invoices/{invoice_id}/pages/{page}.png")
def get_page(invoice_id: int, page: int):
    try:
        return Response(page_png(pdf_bytes(invoice_id), page - 1, 2), media_type="image/png")
    except (pypdfium2.PdfiumError, IndexError):
        raise HTTPException(404, "Page not found")


@app.put("/api/invoices/{invoice_id}")
def correct(invoice_id: int, inv: Invoice, version: Version):
    """Save a person's corrections and run the same checks again."""
    with store.connect() as db:
        row = lock(db, invoice_id, version)
        if row["status"] == "approved":
            raise HTTPException(409, "Approved invoices cannot be edited")
        status, reasons = store.judge(inv, also=store.same_invoice(db, inv, row["file_sha256"]))
        db.execute("""update invoices set data = %s, vendor_tax_id = %s, invoice_no = %s, status = %s, reasons = %s where id = %s""",
                   (inv.model_dump_json(), inv.vendor_tax_id.strip(), inv.invoice_no.strip(), status, reasons, invoice_id))
    return {"status": status, "reasons": reasons}


@app.post("/api/invoices/{invoice_id}/approve")
def approve(invoice_id: int, body: Approval, version: Version):
    try:
        with store.connect() as db:
            row = lock(db, invoice_id, version)
            if row["status"] == "approved":
                raise HTTPException(409, f"Already approved by {row['approved_by']}")
            try:
                inv = Invoice.model_validate(row["data"])
            except ValidationError:
                raise HTTPException(422, "Fill in the invoice before approving it")
            if not inv.vendor_tax_id.strip() or not inv.invoice_no.strip():
                raise HTTPException(422, "Vendor tax ID and invoice number are required")
            db.execute("update invoices set status = 'approved', approved_by = %s where id = %s", (body.approved_by, invoice_id))
    except psycopg.errors.UniqueViolation:
        raise HTTPException(409, "This vendor's invoice number is already approved")
    return {"status": "approved"}


@app.post("/api/invoices/{invoice_id}/reject")
def reject(invoice_id: int, version: Version):
    with store.connect() as db:
        lock(db, invoice_id, version)
        db.execute("update invoices set status = 'rejected', approved_by = null where id = %s", (invoice_id,))
    return {"status": "rejected"}
