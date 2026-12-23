"""Write the processed invoices as static files for the online demo. Run the pipeline first.

    python -m samples.export_demo        writes web/public/demo (not in git)
"""
import json
from pathlib import Path

import pypdfium2
from dotenv import load_dotenv

from api import store
from extract.llm import page_png

OUT = Path(__file__).parent.parent / "web" / "public" / "demo"


def main():
    load_dotenv()
    OUT.mkdir(parents=True, exist_ok=True)
    with store.connect() as db:
        rows = db.execute("select id, file_sha256, data, reasons from invoices order by id desc").fetchall()
    for row in rows:
        pdf = store.pdf_path(row.pop("file_sha256")).read_bytes()
        (OUT / f"{row['id']}.pdf").write_bytes(pdf)
        # Decisions made on this computer are left out: every visitor starts with a fresh queue.
        row |= {"version": "1", "approved_by": None, "status": "needs_review" if row["reasons"] else "ready",
                "pages": len(pypdfium2.PdfDocument(pdf))}
        for n in range(row["pages"]):
            (OUT / f"{row['id']}-{n + 1}.png").write_bytes(page_png(pdf, n, 2))
    (OUT / "invoices.json").write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    print(f"{len(rows)} invoices in {OUT}")


if __name__ == "__main__":
    main()
