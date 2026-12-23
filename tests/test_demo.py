"""The online demo repeats the checks in JavaScript. Both versions must give the same reasons."""
import json
import random
import subprocess
from datetime import date
from decimal import Decimal
from pathlib import Path

from extract.validate import problems

WEB = Path(__file__).parent.parent / "web" / "src" / "demo.js"
TODAY = date(2026, 6, 1)


def in_node(script: str, data):
    code = f"import * as demo from {json.dumps(WEB.as_uri())}; import {{ readFileSync }} from 'node:fs'; const data = JSON.parse(readFileSync(0, 'utf8')); {script}"
    done = subprocess.run(["node", "--input-type=module", "-e", code], input=json.dumps(data), capture_output=True, text=True, encoding="utf-8", check=True)
    return json.loads(done.stdout)


def test_same_reasons_as_python(invoice):
    rng, cases = random.Random(1), []
    steps = [Decimal(s) for s in ("0", "0", "0", "0.01", "-0.01", "0.02", "0.011", "-0.0099", "5")]
    for _ in range(400):
        inv = invoice.model_copy(deep=True)
        for line in inv.lines:
            line.unit_price, line.quantity = Decimal(rng.randint(1, 99999)) / 100, Decimal(rng.randint(1, 500)) / 10
            line.amount = round(line.unit_price * line.quantity, 2) + rng.choice(steps)
        inv.subtotal = sum(line.amount for line in inv.lines) + rng.choice(steps)
        inv.tax = Decimal(rng.randint(0, 9999)) / 100
        inv.total = inv.subtotal + inv.tax + rng.choice(steps)
        inv.issue_date = rng.choice([TODAY, date(2026, 6, 2), date(2016, 1, 1), date(2015, 12, 31)])
        if rng.random() < .1:
            inv.lines, inv.vendor_name, inv.total = [], " ", Decimal(0)
        cases.append(inv)
    answers = in_node("console.log(JSON.stringify(data.map(i => demo.problems(i, '2026-06-01'))))", [json.loads(c.model_dump_json()) for c in cases])
    expected = [problems(c, TODAY) for c in cases]
    assert answers == expected
    assert [] in expected and len({tuple(e) for e in expected}) > 10  # the cases cover something


def test_review_flow(invoice):
    good = json.loads(invoice.model_dump_json())
    rows = [{"id": i, "version": "1", "status": "ready", "reasons": [], "approved_by": None, "data": good} for i in (1, 2)]
    answers = in_node("""
      const api = demo.demoApi(async () => data), out = []
      const step = (...a) => api(...a).then(r => out.push(r.status), e => out.push(e.message))
      await step('/invoices/1', 'PUT', { version: '1', body: { ...data[0].data, total: 'x' } })
      await step('/invoices/1/approve', 'POST', { version: '1', body: { approved_by: '=Ann' } })
      await step('/invoices/1', 'PUT', { version: '1', body: data[0].data })
      await step('/invoices/1', 'PUT', { version: '2', body: data[0].data })
      await step('/invoices/2/approve', 'POST', { version: '1', body: { approved_by: 'Ann' } })
      await step('/invoices/2', 'PUT', { version: '1', body: { ...data[1].data, total: '1' } })
      out.push((await api('/invoices/2')).reasons, await demo.approvedCsv(api))
      console.log(JSON.stringify(out))""", rows)
    assert answers[:6] == ["total: Input should be a valid decimal", "approved", "This invoice changed after you opened it",
                           "Approved invoices cannot be edited", "This vendor's invoice number is already approved", "needs_review"]
    assert answers[6] == ["subtotal + tax != total", "same vendor and invoice number as record 1"]
    lines = answers[7].split("\r\n")
    assert len(lines) == 3 and lines[1].endswith(",approved,'=Ann")
