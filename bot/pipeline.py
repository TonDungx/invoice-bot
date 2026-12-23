"""The whole flow in one command: sign in, download, extract, check, export CSV.

    python -m bot.pipeline                  run once
    python -m bot.pipeline --every 24       run now, then every 24 hours
"""
import argparse
import sys
import time
import traceback
from datetime import date
from pathlib import Path

import httpx
from dotenv import load_dotenv

from api import store
from bot.runner import PortalError, run_portal
from extract import llm

CONFIGS = Path(__file__).parent / "configs"


def log(message):
    print(message, flush=True)


def extract_new(db, inbox: Path) -> int:
    """Read every downloaded file that is not in the database yet, so a crashed run continues where it stopped.

    Returns how many files failed. They stay in the inbox for the next run and do not block the others.
    Raises httpx.HTTPError when Ollama is down or a model is missing, because then every file would fail.
    """
    pending, failed = {}, 0
    for path in sorted(inbox.glob("*/*.pdf")):
        pdf = path.read_bytes()
        sha = store.sha256(pdf)
        if sha not in pending and not store.known(db, sha):
            pending[sha] = path, pdf

    def scan_last(item):  # one model swap instead of many
        try:
            return llm.is_scan(item[1])
        except llm.ExtractError:
            return True
    log(f"Extract: {len(pending)} new files")
    try:
        for n, (path, pdf) in enumerate(sorted(pending.values(), key=scan_last), 1):
            started, inv, error = time.perf_counter(), None, ""
            try:
                try:
                    inv = llm.read_pdf(pdf)
                except llm.ExtractError as e:
                    error = str(e)
                status = store.add(db, pdf, inv, error) or "duplicate file"
            except Exception as e:
                if isinstance(e, httpx.HTTPStatusError) and e.response.status_code == 404:
                    raise  # the model is not installed
                if isinstance(e, httpx.HTTPError):
                    llm.ping()
                db.rollback()
                failed += 1
                status = f"FAILED, stays in the inbox ({type(e).__name__}: {e})"
            log(f"  [{n}/{len(pending)}] {path.parent.name}/{path.name}: {status} ({time.perf_counter() - started:.1f}s)")
    finally:
        if pending:
            llm.unload()
    return failed


def run_once(args) -> bool:
    ok = True
    data = store.data_dir()
    for config in sorted(CONFIGS.glob("*.json")):
        log(f"Portal {config.stem}")
        try:
            new, skipped = run_portal(config, args.start, args.end or date.today(), data, log)
            log(f"  {new} new, {skipped} already here")
        except PortalError as e:
            log(f"  FAILED: {e}")
            ok = False
        except Exception as e:  # a problem nobody thought of must not stop the other portals
            traceback.print_exc()
            log(f"  FAILED: {type(e).__name__}: {e}")
            ok = False
    with store.connect() as db:
        try:
            failed = extract_new(db, data / "inbox")
            if failed:
                log(f"  FAILED: {failed} files could not be processed")
                ok = False
        except httpx.HTTPError as e:
            log(f"  FAILED: Ollama is not running or a model is missing ({type(e).__name__}: {e}). Files stay in the inbox for the next run.")
            ok = False
        db.rollback()
        counts = {r["status"]: r["n"] for r in db.execute("select status, count(*) as n from invoices group by 1 order by 1")}
        log(f"Database: {counts}")
        try:
            args.csv.parent.mkdir(parents=True, exist_ok=True)
            args.csv.write_text(store.csv_text(db, ["ready", "approved"]), encoding="utf-8-sig", newline="")
            log(f"CSV with ready and approved invoices: {args.csv}")
        except OSError as e:
            log(f"  FAILED: cannot write {args.csv} ({e.strerror}). Is it open in Excel?")
            ok = False
        for row in db.execute("select invoice_no, reasons from invoices where status = 'needs_review' order by id"):
            log(f"  needs_review {row['invoice_no']}: {'; '.join(row['reasons'])}")
    return ok


def main():
    load_dotenv()
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # Windows uses a legacy code page when output goes to a file
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--from", dest="start", type=date.fromisoformat, default=date(2026, 1, 1))
    parser.add_argument("--to", dest="end", type=date.fromisoformat, help="default: today")
    parser.add_argument("--csv", type=Path, default=Path("out/invoices.csv"))
    parser.add_argument("--every", type=float, metavar="HOURS", help="keep running on this schedule")
    args = parser.parse_args()
    while True:
        try:
            store.init()
            ok = run_once(args)
        except Exception as e:  # for example, the database is away. The next scheduled run tries again.
            traceback.print_exc()
            log(f"FAILED: this run stopped early ({type(e).__name__}: {str(e).strip()})")
            ok = False
        if not args.every:
            sys.exit(0 if ok else 1)
        time.sleep(args.every * 3600)


if __name__ == "__main__":
    main()
