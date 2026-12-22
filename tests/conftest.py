import os
import threading
import time
from datetime import date
from decimal import Decimal
from urllib.parse import urlsplit, urlunsplit

import psycopg
import pytest
import uvicorn
from dotenv import load_dotenv

load_dotenv()
_url = urlsplit(os.environ.get("TEST_DATABASE_URL") or os.environ["DATABASE_URL"])
os.environ["DATABASE_URL"] = urlunsplit(_url._replace(path="/invoice_test"))  # tests never touch the real database
os.environ["CHAOS"] = "0"
os.environ["PORTAL_A_USER"], os.environ["PORTAL_A_PASSWORD"] = "bot@example.com", "demo-a-password"

from extract.validate import Invoice  # noqa: E402
from samples.generate import render  # noqa: E402


@pytest.fixture(scope="session")
def database():
    with psycopg.connect(urlunsplit(_url._replace(path="/postgres")), autocommit=True) as admin:
        if not admin.execute("select 1 from pg_database where datname = 'invoice_test'").fetchone():
            admin.execute("create database invoice_test")
    from api import store
    store.init()


@pytest.fixture
def db(database, tmp_path, monkeypatch):
    from api import store
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    with store.connect() as connection:
        connection.execute("truncate invoices")
        connection.commit()
        yield connection


@pytest.fixture
def invoice():
    """A correct invoice: 2 x 10.00 + 1 x 5.50, 10 % tax."""
    return Invoice(
        vendor_name="Demo Vendor", vendor_tax_id="T-1", invoice_no="INV-1", issue_date=date(2026, 3, 1), currency="USD",
        lines=[dict(description="Paper", quantity=2, unit_price=10, amount=20), dict(description="Pen", quantity=1, unit_price="5.50", amount="5.50")],
        subtotal=Decimal("25.50"), tax=Decimal("2.55"), total=Decimal("28.05"))


@pytest.fixture
def make_pdf(invoice):
    """PDF bytes of the correct invoice, with changed fields and an optional note at the bottom."""
    return lambda note="", **changes: render(invoice.model_copy(update=changes).model_dump(), 1, 10, note)


@pytest.fixture(scope="session")
def portal_a():
    """Demo portal A on a free port. Yields (base url, app)."""
    from portals.a.main import app
    from samples import generate
    if not (generate.OUT / "answers.json").exists():
        generate.main()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning"))
    thread = threading.Thread(target=server.run)
    thread.start()
    deadline = time.time() + 15
    while not server.started and time.time() < deadline:
        time.sleep(0.05)
    port = server.servers[0].sockets[0].getsockname()[1]
    yield f"http://127.0.0.1:{port}", app
    server.should_exit = True
    thread.join(10)
