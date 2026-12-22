"""Real Chrome against the real demo portal, with faults queued on purpose."""
import json
from datetime import date
from pathlib import Path

import httpx
import pytest

from bot.runner import LoginRejected, PortalError, run_portal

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
