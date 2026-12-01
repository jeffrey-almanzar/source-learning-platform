"""Parse a local PDF exactly as the `parse` stage does and print a summary (no database, no queue).

Usage: uv run python scripts/parse_file.py BOOK.pdf [--pages FIRST-LAST] [--out result.json]
Useful for checking a book before uploading it, and for parser regressions.
"""

import argparse
import asyncio
import json
import tempfile
import time
from collections import Counter
from dataclasses import asdict
from pathlib import Path

import pypdfium2 as pdfium

from lp_ai.parsing.docling_parser import DoclingParser
from lp_ai.parsing.ocr import RapidOcrFallback
from lp_ai.parsing.pdf import inspect_pdf
from lp_ai.parsing.pipeline import parse_book


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("pdf", type=Path)
    ap.add_argument("--pages", help="0-based inclusive range, e.g. 24-56")
    ap.add_argument("--out", type=Path)
    args = ap.parse_args()
    pdf = args.pdf
    with tempfile.TemporaryDirectory() as tmp:
        if args.pages:
            first, last = (int(x) for x in args.pages.split("-"))
            src = pdfium.PdfDocument(pdf)
            sub = pdfium.PdfDocument.new()
            sub.import_pages(src, list(range(first, last + 1)))
            pdf = Path(tmp) / "subset.pdf"
            sub.save(pdf)
        facts = inspect_pdf(pdf)
        started = time.perf_counter()
        result = await parse_book(
            pdf,
            facts,
            parser_factory=DoclingParser,
            ocr_factory=RapidOcrFallback,
            checkpoint_dir=Path(tmp) / "ck",
        )
        seconds = time.perf_counter() - started
    print(
        json.dumps(
            {
                **result.metrics,
                "seconds": round(seconds, 1),
                "s_per_page": round(seconds / facts.page_count, 2),
            },
            indent=1,
        )
    )
    print("block kinds:", dict(Counter(b.kind for b in result.blocks)))
    print("roles:", dict(Counter(s.role for s in result.sections)))
    for s in result.sections[:25]:
        print(f"  {'  ' * (s.level - 1)}[{s.role}] {s.title}  pp.{s.page_start}-{s.page_end}")
    labels = list(result.page_labels.items())
    print("page labels (first/last):", labels[:3], labels[-3:])
    if args.out:
        args.out.write_text(
            json.dumps(
                {
                    "blocks": [asdict(b) for b in result.blocks],
                    "sections": [asdict(s) for s in result.sections],
                    "index_terms": result.index_terms,
                    "metrics": result.metrics,
                },
                ensure_ascii=False,
                indent=1,
            )
        )


if __name__ == "__main__":
    asyncio.run(main())
