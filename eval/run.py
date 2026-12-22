"""Measure extraction accuracy on the 50 generated invoices.

    python -m eval.run              all 50
    python -m eval.run --samples samples/out/heldout --name heldout
    python -m eval.run --limit 8    quick look, not saved
"""
import argparse
import json
import platform
import sys
import time
from datetime import date
from pathlib import Path
from statistics import mean, median

from dotenv import load_dotenv

from api.store import judge
from extract import llm
from extract.validate import Invoice

FIELDS = ["vendor_name", "vendor_tax_id", "invoice_no", "issue_date", "currency", "subtotal", "tax", "total"]


def compare(got: Invoice | None, want: Invoice):
    result = {f: got is not None and getattr(got, f) == getattr(want, f) for f in FIELDS}
    numbers = lambda inv: [(l.quantity, l.unit_price, l.amount) for l in inv.lines]
    names = lambda inv: [l.description for l in inv.lines]
    result["lines: all numbers"] = got is not None and numbers(got) == numbers(want)
    result["lines: all descriptions"] = got is not None and names(got) == names(want)
    return result


def main():
    load_dotenv()
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int)
    parser.add_argument("--scans", action="store_true", help="only the scans")
    parser.add_argument("--samples", type=Path, default=Path("samples/out"))
    parser.add_argument("--name", default="results", help="output file name in eval/")
    args = parser.parse_args()
    answers = json.loads((args.samples / "answers.json").read_text("utf-8"))
    answers.sort(key=lambda a: a["scan"])
    if args.scans:
        answers = [a for a in answers if a["scan"]]
    rows = []
    for a in answers[:args.limit]:
        want, got, error = Invoice.model_validate(a["invoice"]), None, None
        pdf = (args.samples / a["file"]).read_bytes()
        started = time.perf_counter()
        try:
            got = llm.read_pdf(pdf)
        except llm.ExtractError as e:
            error = str(e)
        seconds = time.perf_counter() - started
        reasons = judge(got, error, pdf)[1]
        fields = compare(got, want)
        rows.append({"file": a["file"], "scan": a["scan"], "wrong_total": a["wrong_total"], "seconds": round(seconds, 1),
                     "fields": fields, "reasons": reasons, "got": got and got.model_dump(mode="json")})
        bad = [f for f, ok in fields.items() if not ok]
        print(f"{a['file']} {'scan' if a['scan'] else 'text'} {seconds:5.1f}s wrong={bad} reasons={reasons}", flush=True)
    llm.unload()

    groups = {"text PDF": [r for r in rows if not r["scan"]], "scan": [r for r in rows if r["scan"]]}
    groups = {k: v for k, v in groups.items() if v}
    lines = [f"| Field | {' | '.join(f'{k} ({len(v)})' for k, v in groups.items())} |", "|---|" + "---|" * len(groups)]
    for f in rows[0]["fields"]:
        lines.append(f"| {f} | " + " | ".join(f"{sum(r['fields'][f] for r in g)}/{len(g)}" for g in groups.values()) + " |")
    lines.append("| every field correct | " + " | ".join(f"{sum(all(r['fields'].values()) for r in g)}/{len(g)}" for g in groups.values()) + " |")
    lines.append("| seconds per invoice, median (mean) | " + " | ".join(f"{median(r['seconds'] for r in g):.1f} ({mean(r['seconds'] for r in g):.1f})" for g in groups.values()) + " |")
    wrong = [r for r in rows if r["wrong_total"]]
    text = [r for r in rows if not r["scan"] and not r["wrong_total"]]
    misread = [r for r in rows if not all(r["fields"].values())]
    silent = [r["file"] for r in misread if r["scan"] and r["reasons"] == [llm.SCAN_REASON]]
    ready = [r["file"] for r in misread if not r["reasons"]]
    summary = "\n".join([*lines, "",
        f"- Invoices with a wrong printed total sent to review: {sum(bool(r['reasons']) for r in wrong)}/{len(wrong)}",
        f"- Correct text invoices sent to review anyway: {sum(bool(r['reasons']) for r in text)}/{len(text)}",
        f"- Scans sent to review (all of them, by rule): {sum(bool(r['reasons']) for r in rows if r['scan'])}/{sum(r['scan'] for r in rows)}",
        f"- Misread invoices marked ready: {len(ready)} {ready or ''}",
        f"- Misread scans where only the rule for scans asks for a person: {len(silent)} {silent or ''}"]).replace(" \n", "\n").rstrip()
    print("\n" + summary)
    if not args.limit and not args.scans:
        Path(f"eval/{args.name}.json").write_text(json.dumps({"date": date.today().isoformat(), "models": llm.models(),
            "machine": platform.platform(), "rows": rows}, indent=1), encoding="utf-8")
        Path(f"eval/{args.name}.md").write_text(summary + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
