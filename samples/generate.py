"""Generate 50 fictitious invoices (4 layouts) and the correct answers.

    python -m samples.generate
    python -m samples.generate --seed 7 --out samples/out/heldout     another set, for measuring

Output is deterministic. Ten PDFs are image-only "scans". Five invoices print a
wrong total on purpose; the answer file holds what is PRINTED, not what is right.
"""
import argparse
import io
import json
import random
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import pypdfium2
from PIL import Image, ImageFilter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

OUT = Path(__file__).parent / "out"
WRONG_TOTAL = {4, 13, 22, 31, 45}  # invoice indexes; 45 is also a scan
SCANS = {5, 10, 15, 20, 25, 30, 35, 40, 45, 50}

# template, vendor, tax id, currency, tax rate %
VENDORS = [
    (1, "Northwind Paper Demo Ltd", "GB902174415", "GBP", 20),
    (2, "Blue Harbor Freight Demo LLC", "US-47-3310982", "USD", 0),
    (3, "Muster Werkzeug Demo GmbH", "DE811907254", "EUR", 19),
    (4, "Lotus Office Supply Demo JSC", "0109876543", "USD", 10),
    (1, "Cedar IT Services Demo Inc", "US-82-1140077", "USD", 7),
    (2, "Kestrel Packaging Demo Pty", "AU53004085616", "AUD", 10),
    (3, "Alpen Druck Demo AG", "ATU64938201", "EUR", 20),
    (4, "Mekong Print Demo Co", "0312345678", "USD", 8),
]
ITEMS = [
    ("A4 copy paper, 80 gsm, box", 21), ("Laser toner cartridge, black", 64), ("Shipping, zone 2, per pallet", 118),
    ("Customs paperwork fee", 45), ("On-site support, hours", 72), ("Corrugated carton 40x30x30", 2),
    ("Bubble wrap roll 50 m", 17), ("Business cards, set of 250", 29), ("Steel drill bit set", 38),
    ("Network cable Cat6, 5 m", 6), ("Office chair, mesh back", 139), ("Poster print A2, matte", 11),
]
CENT = Decimal("0.01")


def money(value, style):
    text = f"{value:,.2f}"
    return text.translate(str.maketrans(",.", ".,")) if style == 3 else text


def make_invoice(i, rng):
    template, vendor, tax_id, currency, rate = VENDORS[i % len(VENDORS)]
    lines = []
    for description, base in rng.sample(ITEMS, rng.randint(2, 6)):
        qty = Decimal(rng.randint(1, 40))
        if "hours" in description:
            qty += Decimal("0.5")
        price = Decimal(base) + Decimal(rng.randint(0, 99)) / 100
        lines.append({"description": description, "quantity": qty, "unit_price": price,
                      "amount": (qty * price).quantize(CENT, ROUND_HALF_UP)})
    subtotal = sum(line["amount"] for line in lines)
    tax = (subtotal * rate / 100).quantize(CENT, ROUND_HALF_UP)
    total = subtotal + tax
    if i in WRONG_TOTAL:
        total += rng.choice([Decimal("10.00"), Decimal("-9.00"), Decimal("100.00"), Decimal("0.90")])
    number = {1: f"INV-2026-{1000 + i}", 2: f"BH{26000 + i}", 3: f"RE-{i:03d}/2026", 4: f"HD{i:05d}"}[template]
    return template, rate, {
        "vendor_name": vendor, "vendor_tax_id": tax_id, "invoice_no": number,
        "issue_date": date(2026, 1, 5) + timedelta(days=i * 6 + rng.randint(0, 4)), "currency": currency,
        "lines": lines, "subtotal": subtotal, "tax": tax, "total": total}


def render(inv, template, rate, note=""):
    """Return PDF bytes. `note` is free text at the bottom (the tests use it for prompt injection)."""
    font = {1: "Helvetica", 2: "Times-Roman", 3: "Helvetica", 4: "Courier"}[template]
    bold = {"Helvetica": "Helvetica-Bold", "Times-Roman": "Times-Bold", "Courier": "Courier-Bold"}[font]
    accent = {1: "#1f3a5f", 2: "#7a2e1d", 3: "#222222", 4: "#22553c"}[template]
    body = ParagraphStyle("body", fontName=font, fontSize=10, leading=14)
    right = ParagraphStyle("right", parent=body, alignment=2)
    head = ParagraphStyle("head", fontName=bold, fontSize=20, leading=26, textColor=colors.HexColor(accent))
    d, cur = inv["issue_date"], inv["currency"]
    shown_date = {1: d.strftime("%d %b %Y"), 2: d.strftime("%B %d, %Y"), 3: d.strftime("%d.%m.%Y"), 4: d.isoformat()}[template]
    words = {
        1: ("INVOICE", "VAT No", "Invoice number", "Invoice date", ["Description", "Qty", "Unit price", "Amount"], "Subtotal", f"VAT {rate}%", "Total due"),
        2: ("Tax Invoice", "Tax ID", "Ref.", "Issued", ["Item", "Rate", "Units", "Line total"], "Net", f"Tax ({rate}%)", "AMOUNT PAYABLE"),
        3: ("Rechnung / Invoice", "USt-IdNr. / VAT ID", "Rechnung Nr.", "Datum", ["Pos.", "Artikel", "Menge", "Einzelpreis", "Betrag"], "Zwischensumme", f"MwSt. {rate}%", "Gesamtbetrag"),
        4: ("BILL", "MST/Tax code", "Bill no", "Date", ["Qty", "Goods or service", "Price", "Amount"], "Sub-total", f"VAT ({rate}%)", "Grand total"),
    }[template]
    title, tax_label, no_label, date_label, header, sub_label, rate_label, total_label = words

    rows = [header]
    for n, line in enumerate(inv["lines"], 1):
        qty = f"{line['quantity'].normalize():f}"
        qty = qty.replace(".", ",") if template == 3 else qty
        price, amount = money(line["unit_price"], template), money(line["amount"], template)
        rows.append({1: [line["description"], qty, price, amount], 2: [line["description"], price, qty, amount],
                     3: [str(n), line["description"], qty, price, amount], 4: [qty, line["description"], price, amount]}[template])
    widths = {1: [85, 20, 32, 33], 2: [85, 32, 20, 33], 3: [12, 75, 20, 31, 32], 4: [18, 84, 32, 36]}[template]
    table = Table(rows, colWidths=[w * mm for w in widths], hAlign="LEFT")
    style = [("FONT", (0, 0), (-1, -1), font, 10), ("FONT", (0, 0), (-1, 0), bold, 10),
             ("ALIGN", (2 if template == 4 else 1 if template != 3 else 2, 0), (-1, -1), "RIGHT"),
             ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]
    if template == 1:
        style += [("GRID", (0, 0), (-1, -1), .5, colors.grey), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e6ecf3"))]
    elif template == 2:
        style += [("LINEBELOW", (0, 0), (-1, 0), 1.2, colors.HexColor(accent))]
    elif template == 3:
        style += [("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f1f1f1")]), ("LINEABOVE", (0, 0), (-1, 0), 1, colors.black)]
    else:
        style += [("LINEBELOW", (0, 0), (-1, -1), .4, colors.grey, None, (1, 2))]
    table.setStyle(TableStyle(style))

    symbol = {"USD": "$", "GBP": "£", "AUD": "A$"}.get(cur, "") if template == 2 else ""
    sums = Table([[sub_label, f"{symbol}{money(inv['subtotal'], template)}"], [rate_label, f"{symbol}{money(inv['tax'], template)}"],
                  [f"{total_label} ({cur})", f"{symbol}{money(inv['total'], template)}"]], colWidths=[60 * mm, 36 * mm], hAlign="RIGHT")
    sums.setStyle(TableStyle([("FONT", (0, 0), (-1, 1), font, 10), ("FONT", (0, 2), (-1, 2), bold, 11),
                              ("ALIGN", (1, 0), (1, -1), "RIGHT"), ("LINEABOVE", (0, 2), (-1, 2), .8, colors.black)]))

    seller = [Paragraph(f"<b>{inv['vendor_name']}</b>", body), Paragraph("12 Sample Street, Demo City", body),
              Paragraph(f"{tax_label}: {inv['vendor_tax_id']}", body)]
    # The buyer has a tax id too: a realistic trap for the extractor.
    buyer = [Paragraph("Bill to: Acme Buyer Demo Corp", body), Paragraph("Customer tax ID: 99-0000001", body)]
    meta = [Paragraph(f"{no_label}: {inv['invoice_no']}", right if template in (2, 4) else body),
            Paragraph(f"{date_label}: {shown_date}", right if template in (2, 4) else body)]
    gap = Spacer(1, 7 * mm)
    top = {1: [Paragraph(title, head), *seller, gap, *meta, gap, *buyer], 2: [*meta, Paragraph(title, head), *buyer, gap],
           3: [*seller, gap, Paragraph(title, head), *meta, gap, *buyer], 4: [Paragraph(title, head), *meta, *buyer, gap, *seller]}[template]
    story = [*top, gap, table, gap, sums, gap]
    if template == 2:
        story += [Paragraph("Issued by", body), *seller, gap]
    if note:
        story += [Paragraph(note, body), gap]
    story.append(Paragraph("Fictitious demo document. Not a real invoice.", ParagraphStyle("foot", parent=body, fontSize=8, textColor=colors.grey)))
    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm, topMargin=18 * mm,
                      title=f"Demo invoice {inv['invoice_no']}", invariant=1).build(story)
    return buf.getvalue()


def scan(pdf, rng):
    """Turn a PDF into a slightly crooked, noisy, image-only PDF."""
    page = pypdfium2.PdfDocument(pdf)[0].render(scale=2).to_pil().convert("L")
    page = page.rotate(rng.uniform(-0.8, 0.8), fillcolor=255, resample=Image.Resampling.BICUBIC).filter(ImageFilter.GaussianBlur(0.6))
    noise = Image.frombytes("L", page.size, rng.randbytes(page.size[0] * page.size[1]))
    buf = io.BytesIO()
    stamp = date(2026, 1, 1).timetuple()
    Image.blend(page, noise, 0.07).save(buf, "PDF", resolution=144, quality=80, creationDate=stamp, modDate=stamp)
    return buf.getvalue()


def main(out=OUT, seed=2026):
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("*.pdf"):
        old.unlink()
    rng = random.Random(seed)
    answers = []
    for i in range(1, 51):
        template, rate, inv = make_invoice(i, rng)
        pdf = render(inv, template, rate)
        if i in SCANS:
            pdf = scan(pdf, rng)
        name = f"invoice-{i:03d}.pdf"
        (out / name).write_bytes(pdf)
        answers.append({"file": name, "portal": "a" if i <= 25 else "b", "template": template,
                        "scan": i in SCANS, "wrong_total": i in WRONG_TOTAL, "invoice": inv})
    (out / "answers.json").write_text(json.dumps(answers, indent=1, default=str), encoding="utf-8")
    print(f"{len(answers)} invoices in {out}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", type=int, default=2026)
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()
    main(args.out, args.seed)
