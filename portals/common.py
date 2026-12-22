"""What both fake supplier portals share: sessions, invoice list and simulated faults."""
import json
import os
import random
import secrets
import time
from collections import defaultdict, deque
from datetime import date
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, Response

SAMPLES = Path(__file__).parent.parent / "samples" / "out"
PAGE_SIZE = 10


class LoginRequired(Exception):
    pass


class Chaos:
    """Random slowness, HTTP 500 and expired sessions, plus faults queued by the tests.

    One client gets at most two faults in any 12 requests in a row, so a bot that tries every
    step three times always gets through. Why 12: a fault spoils one try, and one try to sign in
    is 3 requests (form, submit, landing page). The longest step is an expired session, then a
    failed sign-in, a good sign-in and the page again: 1 + 3 + 3 + 1 = 8 requests. Three tries to
    sign in are 9.
    """
    WINDOW, MAX_FAULTS = 12, 2

    def __init__(self, enabled):
        self.enabled, self.rng = enabled, random.Random()
        self.queue = []
        self.recent = defaultdict(lambda: deque(maxlen=self.WINDOW - 1))  # client -> was each request a fault?

    def next_fault(self, client=""):
        if self.queue:
            return self.queue.pop(0)
        if not self.enabled:
            return None
        time.sleep(self.rng.uniform(0, 0.8))
        recent = self.recent[client]
        fault = self.rng.choices([None, "500", "expire"], [80, 14, 6])[0]
        if sum(recent) >= self.MAX_FAULTS:
            fault = None
        recent.append(fault is not None)
        return fault


def create_portal(letter, login_path):
    app = FastAPI(title=f"Demo portal {letter.upper()}", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.chaos = Chaos(os.environ.get("CHAOS") == "1")
    app.state.sessions = set()
    app.state.account = (os.environ[f"PORTAL_{letter.upper()}_USER"], os.environ[f"PORTAL_{letter.upper()}_PASSWORD"])

    @app.middleware("http")
    async def faults(request: Request, call_next):
        if request.url.path in ("/healthz", "/_faults", "/favicon.ico"):
            return await call_next(request)
        fault = await run_in_threadpool(app.state.chaos.next_fault, request.client.host)
        if fault == "500":
            return HTMLResponse("<h1>500 Internal Server Error</h1><p>Simulated fault.</p>", 500)
        if fault == "expire":
            app.state.sessions.discard(request.cookies.get("session"))
        return await call_next(request)

    @app.exception_handler(LoginRequired)
    async def to_login(request, exc):
        return Response(status_code=303, headers={"location": login_path})

    @app.get("/healthz")
    def healthz():
        return {"ok": True}

    @app.post("/_faults")
    def queue_faults(faults: list[str]):
        """Test hook: the next requests fail in this order ("500", "expire" or "" for none)."""
        app.state.chaos.queue = list(faults)
        return {"queued": len(faults)}

    return app


def sign_in(app, user, password):
    """Return a new session token, or None when the credentials are wrong."""
    ok = [secrets.compare_digest(a.encode(), b.encode()) for a, b in zip((user, password), app.state.account)]
    if not all(ok):
        return None
    token = secrets.token_urlsafe(24)
    app.state.sessions.add(token)
    return token


def require_login(app, request):
    if request.cookies.get("session") not in app.state.sessions:
        raise LoginRequired


def invoices(letter, start: date, end: date, page: int):
    """One page of this portal's invoices, and whether another page follows."""
    rows = [a for a in json.loads((SAMPLES / "answers.json").read_text("utf-8"))
            if a["portal"] == letter and start.isoformat() <= a["invoice"]["issue_date"] <= end.isoformat()]
    first = (page - 1) * PAGE_SIZE
    return rows[first:first + PAGE_SIZE], len(rows) > first + PAGE_SIZE, len(rows)


def pdf(letter, number: int):
    path = SAMPLES / f"invoice-{number:03d}.pdf"
    if not path.is_file() or (number <= 25) != (letter == "a"):
        return HTMLResponse("Not found", 404)
    return Response(path.read_bytes(), media_type="application/pdf")
