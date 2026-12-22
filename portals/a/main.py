"""Demo portal A: classic table layout."""
from datetime import date
from pathlib import Path

from fastapi import Form, Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates

from portals import common

app = common.create_portal("a", "/login")
html = Jinja2Templates(Path(__file__).parent)


@app.get("/")
@app.get("/login")
def login_page(request: Request):
    return html.TemplateResponse(request, "login.html")


@app.post("/login")
def login(request: Request, email: str = Form(), password: str = Form()):
    token = common.sign_in(app, email, password)
    if not token:
        return html.TemplateResponse(request, "login.html", {"error": "Wrong email or password."}, status_code=401)
    response = RedirectResponse("/invoices", 303)
    response.set_cookie("session", token, httponly=True, samesite="lax")
    return response


@app.get("/invoices")
def invoice_list(request: Request, page: int = 1):
    common.require_login(app, request)
    start = date.fromisoformat(request.query_params.get("from") or "2026-01-01")
    end = date.fromisoformat(request.query_params.get("to") or date.today().isoformat())
    rows, more, count = common.invoices("a", start, end, page)
    return html.TemplateResponse(request, "invoices.html", {"rows": rows, "more": more, "count": count, "start": start, "end": end, "page": page})


@app.get("/invoices/{number}.pdf")
def download(request: Request, number: int):
    common.require_login(app, request)
    return common.pdf("a", number)
