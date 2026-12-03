"""Phase 3 follow-up from Phase 2: does re-OCRing scans that carry someone else's OCR layer help?

Parses the ground-truth pages of the 1920 scan (evals/golden/parsing/gt/adv-*.json) twice with
the production parser: default mode (Docling trusts the Internet Archive OCR layer) and full-page
OCR (PageInfo.ocr_text_layer pages, Apple Vision on macOS). Metric as in Spike A: body word
accuracy = 1 - word edit distance / max(len), furniture excluded on both sides; seconds per page.

Usage: uv run python scripts/measure_reocr.py ../../evals/results/parsing/DATE-reocr.json
"""

import json
import re
import sys
import time
import unicodedata
from pathlib import Path
from statistics import mean

from lp_ai.parsing.docling_parser import DoclingParser
from lp_ai.parsing.pdf import inspect_pdf

REPO = Path(__file__).resolve().parents[3]
PDF = REPO / "evals/fixtures/golden/principles-of-advertising-1920.pdf"
GT = sorted((REPO / "evals/golden/parsing/gt").glob("adv-*.json"))


def words(text: str) -> list[str]:
    text = unicodedata.normalize("NFKC", text).replace("\u2019", "'").replace("\u2018", "'")
    return re.findall(r"[a-z0-9$%']+", text.lower())


def edit_distance(a: list[str], b: list[str]) -> int:
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i]
        for j, y in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (x != y)))
        prev = cur
    return prev[-1]


def accuracy(gt: list[str], pred: list[str]) -> float:
    return 1 - edit_distance(gt, pred) / max(1, len(gt), len(pred))


def main() -> None:
    out = Path(sys.argv[1])
    facts = inspect_pdf(PDF)
    rows = []
    for full_page in (False, True):
        parser = DoclingParser(full_page_ocr=full_page)
        parser.parse_pages(PDF, 0, 0)  # warm-up: model loading is not per-page cost
        for f in GT:
            gt = json.loads(f.read_text())
            page = gt["page_index"]
            started = time.monotonic()
            items = parser.parse_pages(PDF, page, page)
            seconds = time.monotonic() - started
            gt_words = [
                w
                for r in gt["regions"]
                if r["label"] not in {"furniture", "figure_text"}
                for w in words(r["text"])
            ]
            pred = [
                w for i in items if i.kind not in {"furniture", "figure"} for w in words(i.text)
            ]
            rows.append(
                {
                    "mode": "full_page_ocr" if full_page else "existing_ocr_layer",
                    "page": page,
                    "ocr_text_layer_detected": facts.pages[page].ocr_text_layer,
                    "accuracy": round(accuracy(gt_words, pred), 4),
                    "seconds": round(seconds, 2),
                }
            )
            print(rows[-1], flush=True)
        parser.close()
    summary = {
        mode: {
            "accuracy": round(mean(r["accuracy"] for r in rows if r["mode"] == mode), 4),
            "seconds_per_page": round(mean(r["seconds"] for r in rows if r["mode"] == mode), 2),
        }
        for mode in ("existing_ocr_layer", "full_page_ocr")
    }
    detected = sum(p.ocr_text_layer for p in facts.pages)
    result = {
        "pdf": PDF.name,
        "pages_with_ocr_text_layer": f"{detected}/{facts.page_count}",
        "summary": summary,
        "pages": rows,
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
