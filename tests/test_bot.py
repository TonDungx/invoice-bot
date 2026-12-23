"""Real Chrome against the real demo portal, with faults queued on purpose."""
import argparse
import json
import os
import signal
import threading
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest

from bot import pipeline, runner
from bot.runner import LoginRejected, PortalError, run_portal
from selenium.common.exceptions import WebDriverException
from tests.test_chaos import Script

pytestmark = pytest.mark.browser
CONFIG = Path("bot/configs/portal-a.json")
PERIOD = date(2026, 1, 1), date(2026, 3, 15)  # 11 or more invoices, so the list has two pages


@pytest.fixture
def portal(portal_a, monkeypatch):
    url, app = portal_a
    monkeypatch.setenv("PORTAL_A_URL", url)
    app.state.chaos.queue = []
    return lambda *faults: httpx.post(url + "/_faults", json=faults).raise_for_status()


def test_two_http_500_then_success(portal, tmp_path):
    # Login page, list page and one download each fail twice, and the session expires once.
    portal("500", "500", "", "", "", "500", "500", "", "", "500", "500", "", "expire")
    log = []
    new, skipped = run_portal(CONFIG, *PERIOD, tmp_path, log.append)
    files = list((tmp_path / "inbox" / "demo-portal-a").glob("*.pdf"))
    assert new == len(files) > 10 and skipped == 0
    assert all(f.read_bytes().startswith(b"%PDF") for f in files)
    text = "\n".join(log)
    assert text.count("HTTP 500") == 6 and "session expired" in text


def test_run_again_after_a_failed_run(portal, tmp_path):
    # Sign in, list and three files work, then the portal is down for good.
    portal("", "", "", "", "", "", "", *["500"] * 3)
    with pytest.raises(PortalError):
        run_portal(CONFIG, *PERIOD, tmp_path)
    before = len(list((tmp_path / "inbox").rglob("*.pdf")))
    assert before > 0
    assert list((tmp_path / "errors").glob("*.png")) and list((tmp_path / "errors").glob("*.html"))
    new, skipped = run_portal(CONFIG, *PERIOD, tmp_path)
    assert skipped == before and new > 0
    assert run_portal(CONFIG, *PERIOD, tmp_path) == (0, before + new)


def test_wrong_password_is_not_retried(portal, tmp_path, monkeypatch):
    monkeypatch.setenv("PORTAL_A_PASSWORD", "wrong")
    log = []
    with pytest.raises(LoginRejected):
        run_portal(CONFIG, *PERIOD, tmp_path, log.append)
    assert not any("try 2" in line for line in log)


def test_changed_layout_stops_with_evidence(portal, tmp_path, monkeypatch):
    monkeypatch.setattr("bot.runner.WAIT_SECONDS", 1)
    config = json.loads(CONFIG.read_text("utf-8"))
    config["list"]["row"] = ".renamed-by-the-portal"
    changed = tmp_path / "changed.json"
    changed.write_text(json.dumps(config), encoding="utf-8")
    with pytest.raises(PortalError, match="layout changed"):
        run_portal(changed, *PERIOD, tmp_path)
    assert list((tmp_path / "errors").glob("*.png"))


def test_empty_period_is_not_an_error(portal, tmp_path):
    assert run_portal(CONFIG, date(2020, 1, 1), date(2020, 1, 2), tmp_path) == (0, 0)


def test_worst_case_of_the_random_faults(portal, portal_a, tmp_path, monkeypatch):
    """Form, submit and landing page each fail once in the same sign-in, if the portal lets them."""
    chaos = portal_a[1].state.chaos
    monkeypatch.setattr(chaos, "enabled", True)
    monkeypatch.setattr(chaos, "rng", Script(["500", None, "500", None, None, "500"]))
    log = []
    new, _ = run_portal(CONFIG, *PERIOD, tmp_path, log.append)
    assert new > 10 and "\n".join(log).count("HTTP 500") == 2


def test_wrong_next_selector_is_noticed(portal, tmp_path):
    config = json.loads(CONFIG.read_text("utf-8"))
    config["list"]["next"] = "a.renamed-by-the-portal"
    changed = tmp_path / "changed.json"
    changed.write_text(json.dumps(config), encoding="utf-8")
    with pytest.raises(PortalError, match=r"lists 11 invoices but the bot found 10"):
        run_portal(changed, *PERIOD, tmp_path)
    assert list((tmp_path / "errors").glob("*.png")) and list((tmp_path / "errors").glob("*.html"))


@pytest.fixture
def stub(tmp_path, monkeypatch):
    """A tiny portal with any list of links. files: link -> (status, body)."""
    class Handler(BaseHTTPRequestHandler):
        files, following, hits, rows, count = {}, "", [], None, None  # rows, count: what the list shows, when it differs from files

        def do_GET(self):
            self.hits.append(self.path)
            if self.path == "/login":
                self.answer(200, b"<form method=post><input id=u><input id=p><button>Go</button></form>")
            elif self.path.startswith("/list"):
                links = self.rows(self.path) if callable(self.rows) else self.rows or list(self.files)
                items = "".join(f"<li><a href='{link}'>PDF</a></li>" for link in links)
                following = self.following(self.path) if callable(self.following) else self.following
                count = self.count(self.path) if callable(self.count) else self.count
                self.answer(200, f"<ul>{items}</ul><b>{count or len(links)}</b>{following}".encode())
            else:
                self.answer(*self.files.get(self.path, (404, b"")))

        def do_POST(self):
            self.send_response(303)
            self.send_header("location", "/list")
            self.end_headers()

        def answer(self, status, body):
            self.send_response(status)
            self.send_header("content-type", "text/html")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"
    monkeypatch.setenv("STUB_SECRET", "x")
    config = tmp_path / "stub.json"
    config.write_text(json.dumps({
        "name": "stub",
        "login": {"url": f"{base}/login", "user_env": "STUB_SECRET", "password_env": "STUB_SECRET",
                  "user_field": "#u", "password_field": "#p", "submit": "button"},
        "list": {"url": f"{base}/list?from={{from}}", "row": "li", "empty": "#none", "download": "a", "next": "a.next", "count": "b"}}))
    Handler.config = config
    yield Handler
    server.shutdown()
    server.server_close()


def test_links_that_differ_only_in_the_query(stub, tmp_path):
    stub.files = {f"/dl?id={n}": (200, b"%PDF-" + str(n).encode()) for n in (1, 2, 3)}
    assert run_portal(stub.config, *PERIOD, tmp_path) == (3, 0)
    assert {f.read_bytes() for f in (tmp_path / "inbox" / "stub").glob("*.pdf")} == {b"%PDF-1", b"%PDF-2", b"%PDF-3"}
    assert run_portal(stub.config, *PERIOD, tmp_path) == (0, 3)


def test_bad_files_do_not_block_the_others(stub, tmp_path):
    stub.files = {"/1.pdf": (404, b"gone"), "/2.pdf": (200, b""), "/3.pdf": (200, b"%PDF-3"), "/4.pdf": (200, b"%PDF-4")}
    with pytest.raises(PortalError, match="2 files failed, 2 new files were saved"):
        run_portal(stub.config, *PERIOD, tmp_path)
    assert {f.read_bytes() for f in (tmp_path / "inbox" / "stub").glob("*.pdf")} == {b"%PDF-3", b"%PDF-4"}


def test_portal_that_goes_down_stops_the_run(portal, tmp_path):
    # Sign in, list and two files work, then nothing does: the bot must not try all the other files.
    portal("", "", "", "", "", "", *["500"] * 100)
    log = []
    with pytest.raises(PortalError, match="invoice list: HTTP 500"):
        run_portal(CONFIG, *PERIOD, tmp_path, log.append)
    assert len([line for line in log if "download" in line]) == 3
    portal()


def test_next_link_to_the_same_page_stops(stub, tmp_path):
    stub.files, stub.count = {"/1.pdf": (200, b"%PDF-1")}, 2
    stub.following = f"<a class=next href='/list?from={PERIOD[0]}'>Next</a>"
    monitor = threading.Timer(20, lambda: setattr(stub, "following", ""))  # lets old code end instead of looping for ever
    monitor.start()
    try:
        with pytest.raises(PortalError, match="lists 2 invoices but the bot found 1"):
            run_portal(stub.config, *PERIOD, tmp_path)
    finally:
        monitor.cancel()
    assert len([h for h in stub.hits if h.startswith("/list?")]) == 1


def test_next_pages_that_repeat_the_same_invoices_stop(stub, tmp_path):
    """?page=2, ?page=3 and so on, all with the same rows: every address is new, so only the rows show the loop."""
    stub.files, stub.count = {"/1.pdf": (200, b"%PDF-1")}, 2
    stub.following = staticmethod(lambda path: f"<a class=next href='/list?page={len(stub.hits)}'>Next</a>" if len(stub.hits) < 30 else "")
    with pytest.raises(PortalError, match="lists 2 invoices but the bot found 1"):
        run_portal(stub.config, *PERIOD, tmp_path)
    assert len([h for h in stub.hits if h.startswith("/list?")]) == 2


def test_two_rows_with_the_same_link(stub, tmp_path):
    stub.files = {"/1.pdf": (200, b"%PDF-1"), "/2.pdf": (200, b"%PDF-2")}
    stub.rows = ["/1.pdf", "/2.pdf", "/2.pdf"]
    assert run_portal(stub.config, *PERIOD, tmp_path) == (2, 0)
    assert run_portal(stub.config, *PERIOD, tmp_path) == (0, 2)


@pytest.mark.parametrize("key", ["user_field", "password_field", "submit"])
def test_wrong_sign_in_selector_is_named(stub, tmp_path, monkeypatch, key):
    monkeypatch.setattr("bot.runner.WAIT_SECONDS", 1)
    config = json.loads(stub.config.read_text("utf-8"))
    config["login"][key] = "#renamed-by-the-portal"
    stub.config.write_text(json.dumps(config), encoding="utf-8")
    with pytest.raises(PortalError, match=f"{key} '#renamed-by-the-portal'"):
        run_portal(stub.config, *PERIOD, tmp_path)


def test_chrome_error_while_the_page_changes_does_not_cost_a_try(stub, tmp_path, monkeypatch):
    """Chrome sometimes answers this when it is asked about a button of the page it is leaving."""
    stub.files, real, raised = {"/1.pdf": (200, b"%PDF-1")}, runner.EC.staleness_of, []

    def staleness_of(element):
        condition = real(element)

        def ask(driver):
            if not raised:
                raised.append(1)
                raise WebDriverException("unknown error: unhandled inspector error: Node with given id does not belong to the document")
            return condition(driver)
        return ask
    monkeypatch.setattr(runner.EC, "staleness_of", staleness_of)
    log = []
    assert run_portal(stub.config, *PERIOD, tmp_path, log.append) == (1, 0)
    assert raised and not any("failed" in line for line in log)


@pytest.mark.parametrize("following", ["#", "javascript:void(0)", "/list?from=2026-01-01", "/list?page={n}"])
def test_last_page_that_still_has_a_next_button(stub, tmp_path, following):
    """The fourth case is a portal that answers ?page=N+1 with the last page again."""
    stub.files = {"/1.pdf": (200, b"%PDF-1"), "/2.pdf": (200, b"%PDF-2")}
    stub.following = staticmethod(lambda path: f"<a class=next href='{following.format(n=len(stub.hits))}'>Next</a>" if len(stub.hits) < 30 else "")
    assert run_portal(stub.config, *PERIOD, tmp_path) == (2, 0)
    stub.count = 3
    with pytest.raises(PortalError, match="lists 3 invoices but the bot found 2"):
        run_portal(stub.config, *PERIOD, tmp_path)


def test_invoice_that_disappears_between_two_pages(stub, tmp_path):
    """Seven invoices on page 1. One is removed, so another one moves from page 2 to page 1 and the bot never sees it."""
    stub.files = {f"/{n}.pdf": (200, b"%PDF-" + str(n).encode()) for n in range(1, 8)}
    second = lambda path: "page=2" in path  # noqa: E731
    stub.rows = staticmethod(lambda path: ["/6.pdf", "/7.pdf"] if second(path) else ["/1.pdf", "/2.pdf", "/3.pdf", "/4.pdf"])
    stub.count = staticmethod(lambda path: 6 if second(path) else 7)
    stub.following = staticmethod(lambda path: "" if second(path) else "<a class=next href='/list?page=2'>Next</a>")
    with pytest.raises(PortalError, match="changed from 7 to 6 while the bot was reading"):
        run_portal(stub.config, *PERIOD, tmp_path)
    assert len(list((tmp_path / "inbox" / "stub").glob("*.pdf"))) == 6  # what was found is kept


def test_pages_in_the_fragment(stub, tmp_path, monkeypatch):
    """/list#page=2: the server sees one address, a script on the page shows the rows."""
    stub.files = {f"/{n}.pdf": (200, b"%PDF-" + str(n).encode()) for n in range(1, 8)}
    stub.rows, stub.count = ["/1.pdf"], 7
    stub.following = """<a class=next href="#">Next</a><script>
        function show() {
          const page = Number(location.hash.slice(6) || 1), all = [[1, 2, 3], [4, 5, 6], [7]][page - 1]
          document.querySelector('ul').innerHTML = all.map(n => `<li><a href="/${n}.pdf">PDF</a></li>`).join('')
          document.querySelector('a.next').href = page < 3 ? '#page=' + (page + 1) : '#'
        }
        addEventListener('hashchange', show); show()</script>"""
    assert run_portal(stub.config, *PERIOD, tmp_path) == (7, 0)


def stop(pid) -> bool:
    try:
        os.kill(pid, signal.SIGTERM)  # on Windows this ends the process at once
        return True
    except OSError:
        return False  # already gone


@pytest.fixture
def browsers(monkeypatch):
    """Every driver that the bot starts. A Chrome that lost its chromedriver is closed after the test."""
    started, make = [], runner.make_driver
    monkeypatch.setattr(runner, "make_driver", lambda: started.append(make()) or started[-1])
    yield started
    for driver in started:
        stop(driver.capabilities["goog:processID"])


@pytest.mark.parametrize("victim", ["chrome", "chromedriver"])
def test_dead_browser_is_reported_and_does_not_stop_the_other_portal(stub, tmp_path, monkeypatch, browsers, db, capsys, victim):
    monkeypatch.setattr("bot.runner.WAIT_SECONDS", 3)
    stub.files, real = {"/1.pdf": (200, b"%PDF-1")}, runner.EC.staleness_of
    folder = tmp_path / "configs"
    folder.mkdir()
    for name in ("a", "b"):
        config = {**json.loads(stub.config.read_text("utf-8")), "name": name}
        (folder / f"{name}.json").write_text(json.dumps(config), encoding="utf-8")

    def staleness_of(element):
        if len(browsers) == 1:
            stop(browsers[0].capabilities["goog:processID"] if victim == "chrome" else browsers[0].service.process.pid)
        return real(element)
    monkeypatch.setattr(runner.EC, "staleness_of", staleness_of)
    monkeypatch.setattr(pipeline, "CONFIGS", folder)
    monkeypatch.setattr(pipeline, "extract_new", lambda *a: 0)
    ok = pipeline.run_once(argparse.Namespace(start=PERIOD[0], end=PERIOD[1], csv=tmp_path / "o.csv"))
    first, second = capsys.readouterr().out.split("Portal b")
    print(first)
    assert not ok and "FAILED" in first and "layout" not in first
    assert "1 new, 0 already here" in second
    assert not stop(browsers[0].capabilities["goog:processID"])  # no Chrome is left behind
