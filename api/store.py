"""Everything that touches PostgreSQL or the stored PDF files."""
import csv
import hashlib
import io
import os
from datetime import date
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

from extract.llm import not_printed
from extract.validate import Invoice, problems

TEXT_COLUMNS = ("vendor_name", "vendor_tax_id", "invoice_no", "currency", "approved_by")
COLUMNS = ("id", "vendor_name", "vendor_tax_id", "invoice_no", "issue_date", "currency", "subtotal", "tax", "total", "status", "approved_by")


def connect():
    return psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row)


def init():
    with connect() as db:
        db.execute("select pg_advisory_xact_lock(3102)")  # api and bot may start together
        db.execute((Path(__file__).parent / "schema.sql").read_text("utf-8"))


def data_dir() -> Path:
    return Path(os.environ.get("DATA_DIR", "data"))


def pdf_path(sha: str) -> Path:
    return data_dir() / "pdfs" / f"{sha}.pdf"


def sha256(pdf: bytes) -> str:
    return hashlib.sha256(pdf).hexdigest()


def known(db, sha: str) -> bool:
    return db.execute("select 1 from invoices where file_sha256 = %s", (sha,)).fetchone() is not None


def judge(inv: Invoice | None, error: str = "", pdf: bytes = b"", also=()):
    """Status and reasons. Pass the PDF when a model read it; a person's corrections need no such check."""
    reasons = problems(inv, date.today()) if inv else [f"could not read the document: {error}"]
    own_tax_id = os.environ.get("BUYER_TAX_ID", "").strip()
    if inv and own_tax_id and inv.vendor_tax_id.strip() == own_tax_id:
        reasons.append("vendor tax ID is our own tax ID, not the vendor's")
    if inv and pdf:
        reasons += not_printed(inv, pdf)
    reasons += also
    return ("needs_review" if reasons else "ready"), reasons


def same_invoice(db, inv: Invoice | None, sha: str) -> list[str]:
    """A warning when another file has this vendor and number. Ignores case, spaces and punctuation, unlike the unique index."""
    if not inv:
        return []
    row = db.execute(
        r"""select id from invoices where file_sha256 <> %s and status <> 'rejected'
              and lower(regexp_replace(vendor_tax_id, '\W|_', '', 'g')) = lower(regexp_replace(%s, '\W|_', '', 'g'))
              and lower(regexp_replace(invoice_no, '\W|_', '', 'g')) = lower(regexp_replace(%s, '\W|_', '', 'g'))
            order by id limit 1""", (sha, inv.vendor_tax_id, inv.invoice_no)).fetchone()
    return [f"same vendor and invoice number as record {row['id']}"] if row else []


def add(db, pdf: bytes, inv: Invoice | None, error: str = ""):
    """Store a new invoice. Returns its status, or None when this exact file is already there."""
    sha = sha256(pdf)
    status, reasons = judge(inv, error, pdf, same_invoice(db, inv, sha))
    path = pdf_path(sha)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(pdf)
    row = db.execute(
        """insert into invoices (file_sha256, vendor_tax_id, invoice_no, data, status, reasons)
           values (%s, %s, %s, %s, %s, %s) on conflict (file_sha256) do nothing returning status""",
        (sha, inv and inv.vendor_tax_id.strip(), inv and inv.invoice_no.strip(),
         inv.model_dump_json() if inv else "{}", status, reasons)).fetchone()
    db.commit()
    return row and row["status"]


def csv_text(db, statuses) -> str:
    out = io.StringIO()
    writer = csv.DictWriter(out, COLUMNS)
    writer.writeheader()
    for row in db.execute("select * from invoices where status = any(%s) order by id", (list(statuses),)):
        record = {k: v for k, v in {**row["data"], **row}.items() if k in COLUMNS}
        for column in TEXT_COLUMNS:
            value = record.get(column) or ""
            # Excel runs a cell that starts like this as a formula.
            record[column] = "'" + value if value.lstrip()[:1] in ("=", "+", "-", "@") and value.strip() else value
        writer.writerow(record)
    return out.getvalue()
