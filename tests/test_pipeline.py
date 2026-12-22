"""One bad file, or a bad environment, must not stop the rest of a run."""
import argparse
import io
import sys
from datetime import date

import httpx
import pytest
from pypdf import PdfWriter

from api import store
from bot import pipeline
from extract import llm


def pdf_with_pages(n):
    writer, out = PdfWriter(), io.BytesIO()
    for _ in range(n):
        writer.add_blank_page(595, 842)
    writer.write(out)
    return out.getvalue()


@pytest.fixture
def run(db, tmp_path, monkeypatch, capsys):
    """Run the pipeline on the given files, without portals. Returns (ok, output)."""
    monkeypatch.setattr(pipeline, "run_portal", lambda *a: (0, 0))
    monkeypatch.setattr(llm, "ping", lambda: None, raising=False)

    def go(csv=tmp_path / "out" / "invoices.csv", **files):
        inbox = tmp_path / "inbox" / "demo"
        inbox.mkdir(parents=True, exist_ok=True)
        for name, content in files.items():
            (inbox / f"{name}.pdf").write_bytes(content)
        ok = pipeline.run_once(argparse.Namespace(start=date(2026, 1, 1), end=None, csv=csv))
        return ok, capsys.readouterr().out
    return go


@pytest.fixture
def model(monkeypatch, invoice):
    """The model answers with the correct invoice."""
    calls = []

    def answer(path, payload, **kwargs):
        calls.append(path)
        return {"message": {"content": invoice.model_dump_json()}}
    monkeypatch.setattr(llm, "ollama", answer)
    return calls


def rows(db):
    return db.execute("select status, reasons from invoices order by id").fetchall()


def test_pdf_without_pages_goes_to_review_and_blocks_nothing(db, run, model, make_pdf):
    ok, _ = run(a_empty=pdf_with_pages(0), b_good=make_pdf())
    assert ok
    assert sorted(r["status"] for r in rows(db)) == ["needs_review", "ready"]


def test_same_file_under_two_links_is_read_once(db, run, model, make_pdf):
    ok, _ = run(first=make_pdf(), second=make_pdf())
    assert ok and len(rows(db)) == 1 and model.count("/api/chat") == 1


def test_empty_page_is_not_shown_to_the_model(db, run, model):
    run(blank=pdf_with_pages(1))
    assert "/api/chat" not in model
    assert rows(db) == [{"status": "needs_review", "reasons": ["could not read the document: every page is empty"]}]


def test_a_scan_is_never_ready_without_a_person(db, run, model, make_pdf):
    import random
    from samples.generate import scan
    run(scan=scan(make_pdf(), random.Random(1)))  # the values are right, but code cannot know that
    assert rows(db) == [{"status": "needs_review", "reasons": ["scan: the values cannot be checked by code, compare them with the image"]}]


def test_one_document_that_ollama_cannot_read_does_not_block_the_others(db, run, model, make_pdf, monkeypatch):
    good = llm.ollama

    def fails_once(path, payload, **kwargs):
        if "poison" in str(payload.get("messages")):
            response = httpx.Response(500, request=httpx.Request("POST", "http://ollama/api/chat"))
            response.raise_for_status()
        return good(path, payload, **kwargs)
    monkeypatch.setattr(llm, "ollama", fails_once)
    ok, output = run(a_bad=make_pdf("poison"), b_good=make_pdf())
    assert not ok
    assert [r["status"] for r in rows(db)] == ["ready"]
    assert "a_bad.pdf: FAILED" in output and "not running" not in output


def test_ollama_down_keeps_the_files(db, run, make_pdf, monkeypatch):
    def down(*args, **kwargs):
        raise httpx.ConnectError("refused")
    monkeypatch.setattr(llm, "ollama", down)
    monkeypatch.setattr(llm, "ping", down)
    ok, output = run(a=make_pdf(), b=make_pdf("second"))
    assert not ok and rows(db) == []
    assert "Ollama is not running" in output


def test_nul_from_the_model_goes_to_review(db, run, model, invoice, make_pdf):
    invoice.vendor_name = "Demo\0Vendor"
    ok, _ = run(a=make_pdf(vendor_name="Demo Vendor"))
    assert ok and [r["status"] for r in rows(db)] == ["needs_review"]


def test_csv_that_cannot_be_written_is_reported(run, tmp_path):
    ok, output = run(csv=tmp_path)  # a folder gives the same PermissionError as a file that is open in Excel
    assert not ok and "cannot write" in output


def test_missing_password_does_not_stop_the_other_portal(run, monkeypatch):
    from bot.runner import load_config
    monkeypatch.setenv("PORTAL_A_URL", "http://a")
    monkeypatch.setenv("PORTAL_B_URL", "http://b")
    monkeypatch.setenv("PORTAL_B_USER", "u")
    monkeypatch.setenv("PORTAL_B_PASSWORD", "p")
    monkeypatch.delenv("PORTAL_A_PASSWORD")
    done = []
    monkeypatch.setattr(pipeline, "run_portal", lambda path, *a: done.append(load_config(path)["name"]) or (0, 0))
    ok, output = run()
    assert not ok and done == ["demo-portal-b"]
    assert "PORTAL_A_PASSWORD is not set" in output


def test_vietnamese_letters_in_a_redirected_log(monkeypatch, database):
    raw = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(raw, encoding="cp1252"))
    monkeypatch.setattr(sys, "argv", ["pipeline"])
    monkeypatch.setattr(pipeline, "run_once", lambda args: pipeline.log("CÔNG TY ĐẠI VIỆT") or True)
    with pytest.raises(SystemExit) as end:
        pipeline.main()
    assert end.value.code == 0 and "ĐẠI VIỆT" in raw.getvalue().decode("utf-8")
