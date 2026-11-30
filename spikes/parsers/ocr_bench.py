"""Spike C: OCR engines on scanned and handwritten pages (docs/EVALUATION.md §2, ADR-011).

Engines: Apple Vision via ocrmac (accurate and fast modes), RapidOCR, Tesseract (CLI), Qwen3-VL 4B
through Ollama, plus the OCR text layer Internet Archive ships with the 1920 scan as a reference.
Metric: word accuracy (1 − word edit distance / max length) against the full page ground truth,
headers and page numbers included (OCR engines don't separate them), and seconds per page.

Usage: uv run python ocr_bench.py OUT.json   (needs Ollama running for the Qwen3-VL row)
"""

from __future__ import annotations

import base64
import io
import json
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from statistics import mean

import httpx
import pypdfium2 as pdfium
from PIL import Image
from rapidfuzz.distance import Levenshtein

from make_subsets import SOURCES
from score import load_gt, norm_words

HERE = Path(__file__).parent
REPO = HERE.parent.parent
DPI = 300
PAGES = [
    ("principles-of-advertising-1920", REPO / "evals/fixtures/golden/principles-of-advertising-1920.pdf", 50),
    (
        "principles-of-advertising-1920",
        REPO / "evals/fixtures/golden/principles-of-advertising-1920.pdf",
        150,
    ),
    (
        "principles-of-advertising-1920",
        REPO / "evals/fixtures/golden/principles-of-advertising-1920.pdf",
        266,
    ),
]
VL_MODEL = "qwen3-vl:4b"


def ocrmac_engine(level: str) -> Callable[[Image.Image], str]:
    from ocrmac import ocrmac

    def run(img: Image.Image) -> str:
        result = ocrmac.OCR(img, recognition_level=level, language_preference=["en-US"]).recognize()
        # Results come back bottom-up in Vision's coordinates; sort top-to-bottom, left-to-right.
        lines = sorted(result, key=lambda r: (-round(r[2][1] + r[2][3], 2), r[2][0]))
        return "\n".join(text for text, _conf, _box in lines)

    return run


def rapidocr_engine() -> Callable[[Image.Image], str]:
    from rapidocr import RapidOCR

    engine = RapidOCR()

    def run(img: Image.Image) -> str:
        out = engine(img)
        return "\n".join(out.txts or [])

    return run


def tesseract(img: Image.Image) -> str:
    with tempfile.NamedTemporaryFile(suffix=".png") as f:
        img.save(f.name)
        return subprocess.run(
            ["tesseract", f.name, "-", "-l", "eng", "--psm", "3"], capture_output=True, text=True, check=True
        ).stdout


def qwen_vl(img: Image.Image) -> str:
    buf = io.BytesIO()
    small = img.copy()
    small.thumbnail((1400, 1400))
    small.save(buf, format="PNG")
    body = {
        "model": VL_MODEL,
        "stream": False,
        # Qwen3-VL ignores `think: false` and spends a 2,048-token budget reasoning, returning no
        # text (measured; the reference platform saw the same). Let it think, with room to answer.
        "think": True,
        "keep_alive": "5m",
        "options": {"temperature": 0, "num_ctx": 12288, "num_predict": 6144},
        "messages": [
            {
                "role": "user",
                "content": "Transcribe all text on this page exactly, in reading order, one line per "
                "printed or handwritten line. Output only the text.",
                "images": [base64.b64encode(buf.getvalue()).decode()],
            }
        ],
    }
    res = httpx.post("http://localhost:11434/api/chat", json=body, timeout=600)
    res.raise_for_status()
    return str(res.json()["message"]["content"])


def text_layer(pdf: Path, page: int) -> str:
    return pdfium.PdfDocument(pdf)[page].get_textpage().get_text_range()


def accuracy(gt_text: str, pred: str) -> float:
    g, p = norm_words(gt_text), norm_words(pred)
    return max(0.0, 1 - Levenshtein.distance(g, p) / max(1, len(g), len(p)))


def fmt(values: list[float] | None, digits: int) -> str:
    return "-" if not values else f"{mean(values):.{digits}f}"


def main() -> None:
    out_path = Path(sys.argv[1])
    only = set(sys.argv[2].split(",")) if len(sys.argv) > 2 else None
    gts = load_gt(include_private=True)
    engines: dict[str, Callable[[Image.Image], str]] = {
        "apple-vision-accurate": ocrmac_engine("accurate"),
        "apple-vision-fast": ocrmac_engine("fast"),
        "rapidocr": rapidocr_engine(),
        "tesseract": tesseract,
        "qwen3-vl-4b": qwen_vl,
    }
    if only:
        engines = {k: v for k, v in engines.items() if k in only}
    rows = []
    pages = list(PAGES)
    if "private-book-1" in SOURCES:
        pages.append(("private-book-1", SOURCES["private-book-1"], 81))  # photographed handwriting
    for doc, pdf, page in pages:
        gt = gts[(doc, page)]
        gt_text = " ".join(r["text"] for r in gt["regions"])
        img = pdfium.PdfDocument(pdf)[page].render(scale=DPI / 72).to_pil().convert("RGB")
        group = "handwriting" if "handwriting_photo" in gt["page_types"] else "scan"
        if doc == "principles-of-advertising-1920":
            rows.append(
                {
                    "engine": "internet-archive-text-layer",
                    "doc": doc,
                    "page": page,
                    "group": group,
                    "accuracy": round(accuracy(gt_text, text_layer(pdf, page)), 3),
                    "seconds": None,
                }
            )
        for name, engine in engines.items():
            if name == "qwen3-vl-4b":
                engine(img)  # warm-up: model load is not counted
            started = time.perf_counter()
            text = engine(img)
            seconds = time.perf_counter() - started
            rows.append(
                {
                    "engine": name,
                    "doc": doc,
                    "page": page,
                    "group": group,
                    "accuracy": round(accuracy(gt_text, text), 3),
                    "seconds": round(seconds, 2),
                }
            )
            print(
                f"{name:28} {doc[:20]:20} p{page:<4} acc {rows[-1]['accuracy']:.3f}  {seconds:6.1f}s",
                flush=True,
            )
    # Unload the vision model so it doesn't hold memory after the benchmark.
    httpx.post("http://localhost:11434/api/generate", json={"model": VL_MODEL, "keep_alive": 0}, timeout=60)

    summary: dict[str, dict[str, dict[str, float | None]]] = {}
    for row in rows:
        b = summary.setdefault(row["engine"], {}).setdefault(row["group"], {"acc": [], "sec": []})  # type: ignore[dict-item]
        b["acc"].append(row["accuracy"])  # type: ignore[union-attr]
        if row["seconds"] is not None:
            b["sec"].append(row["seconds"])  # type: ignore[union-attr]
    print(f"\n{'engine':28}{'scan acc':>10}{'scan s/pg':>11}{'handwr. acc':>13}{'handwr. s':>11}")
    for engine, groups in summary.items():
        s, h = groups.get("scan", {}), groups.get("handwriting", {})
        print(
            f"{engine:28}{fmt(s.get('acc'), 3):>10}{fmt(s.get('sec'), 1):>11}"
            f"{fmt(h.get('acc'), 3):>13}{fmt(h.get('sec'), 1):>11}"
        )
    out_path.write_text(json.dumps({"dpi": DPI, "rows": rows}, indent=1))


if __name__ == "__main__":
    main()
