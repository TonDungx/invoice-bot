"""Demo portal B: card layout, other field names, other URLs."""
from datetime import date
from pathlib import Path

from fastapi import Form, Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates

from portals import common

app = common.create_portal("b", "/account/signin")
html = Jinja2Templates(Path(__file__).parent)


@app.get("/")
@app.get("/account/signin")
def login_page(request: Request):
    return html.TemplateResponse(request, "signin.html")


@app.post("/account/signin")
def login(request: Request, username: str = Form(), passcode: str = Form()):
    token = common.sign_in(app, username, passcode)
    if not token:
        return html.TemplateResponse(request, "signin.html", {"error": "We could not sign you in."}, status_code=401)
    response = RedirectResponse("/documents", 303)
    response.set_cookie("session", token, httponly=True, samesite="lax")
    return response


@app.get("/documents")
def documents(request: Request, start: date = date(2026, 1, 1), end: date | None = None, p: int = 1):
    common.require_login(app, request)
    end = end or date.today()
    rows, more, count = common.invoices("b", start, end, p)
    return html.TemplateResponse(request, "documents.html", {"rows": rows, "more": more, "count": count, "start": start, "end": end, "p": p})


@app.get("/documents/{number}/file")
def download(request: Request, number: int):
    common.require_login(app, request)
    return common.pdf("b", number)
