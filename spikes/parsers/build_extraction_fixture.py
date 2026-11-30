"""Builds the Spike B input: chapter 1 of OpenStax *Principles of Marketing* as analysis units.

Parses the chapter with Docling (the parser chosen in ADR-010), drops page furniture and pictures,
assigns blocks to the book's own sections (PDF bookmarks), and splits sections into analysis units
of at most ~2,500 tokens at block boundaries (docs/CURRICULUM_DESIGN.md §4.2). Also extracts the
chapter's human-written Key Terms, the reference for concept recall (docs/EVALUATION.md §4).

Output (CC BY-NC-SA 4.0 text, attributed in evals/golden/SOURCES.md):
    evals/golden/extraction/ch1-units.json, evals/golden/extraction/ch1-key-terms.json

Usage: uv run python build_extraction_fixture.py
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pymupdf
import pypdfium2 as pdfium

sys.path.insert(0, str(Path(__file__).parent / "adapters"))
from run_docling import convert  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
PDF = REPO / "evals/fixtures/golden/principles-of-marketing.pdf"
OUT = REPO / "evals/golden/extraction"
FIRST, LAST = 24, 56  # 0-based page indices: chapter 1 through its Key Terms
MAX_UNIT_TOKENS = 2500
TEACHING_SECTIONS = re.compile(r"^1\.\d ")
KEEP = {"body", "list_item", "caption", "table", "heading", "quote", "footnote"}


def tokens(text: str) -> int:
    return round(len(text.split()) * 1.35)


def main() -> None:
    toc = [(title, page - 1) for level, title, page in pymupdf.open(PDF).get_toc() if level <= 2]
    sections = [(t, p) for t, p in toc if FIRST <= p <= LAST]

    src = pdfium.PdfDocument(PDF)
    sub = pdfium.PdfDocument.new()
    sub.import_pages(src, list(range(FIRST, LAST + 1)))
    tmp = OUT / "_chapter1.pdf"
    OUT.mkdir(parents=True, exist_ok=True)
    sub.save(tmp)
    pages = convert(tmp)
    tmp.unlink()

    # Section starts come from the PDF bookmarks plus the title's position on its page, not from
    # the parser's heading labels (Docling misses some headings, e.g. "1.7 Ethical Marketing";
    # ADR-010: the section tree is built from bookmarks and font statistics).
    book = pymupdf.open(PDF)
    starts = []
    for title, page in sections:
        hits = book[page].search_for(title)
        starts.append(((page, hits[0].y0 - 1 if hits else 0.0), title))
    starts.sort()

    by_section: dict[str, list[dict[str, object]]] = {}
    for offset, items in enumerate(pages):
        page = FIRST + offset
        for it in items:
            if it["kind"] not in KEEP or not it["text"]:
                continue
            text = str(it["text"])
            y = float(it["bbox"][1]) if it["bbox"] else 0.0  # type: ignore[index]
            current = starts[0][1]
            for (sp, sy), title in starts:
                if (sp, sy) <= (page, y):
                    current = title
            if it["kind"] == "heading" and text.strip() == current:
                continue
            by_section.setdefault(current, []).append({"kind": it["kind"], "text": text, "page": page})

    units = []
    for title, _page in sections:
        if not TEACHING_SECTIONS.match(title):
            continue
        blocks = by_section.get(title, [])
        chunk: list[dict[str, object]] = []
        size = 0
        for block in blocks:
            t = tokens(str(block["text"]))
            if chunk and size + t > MAX_UNIT_TOKENS:
                units.append((title, chunk))
                chunk, size = [], 0
            chunk.append(block)
            size += t
        if chunk:
            units.append((title, chunk))

    out_units = [
        {
            "unit_id": f"ch1-u{i:02d}",
            "section_path": ["1 Marketing and Customer Value", title],
            "blocks": [{"id": f"B{j}", **b} for j, b in enumerate(blocks)],
            "tokens": sum(tokens(str(b["text"])) for b in blocks),
        }
        for i, (title, blocks) in enumerate(units)
    ]
    (OUT / "ch1-units.json").write_text(json.dumps(out_units, indent=1, ensure_ascii=False) + "\n")

    # Key Terms: each entry is a bold term followed by its definition in the text layer.
    key_terms = []
    kt_start = next(p for t, p in sections if t == "Key Terms")
    for page in range(kt_start, LAST + 1):
        for block in book[page].get_text("dict")["blocks"]:
            for line in block.get("lines", []):
                spans = line["spans"]
                if spans and spans[0]["flags"] & 16 and spans[0]["size"] < 10:
                    term = spans[0]["text"].strip()
                    rest = "".join(sp["text"] for sp in spans[1:]).strip()
                    if re.search("[A-Za-z]", term) and rest and not term.endswith("•"):
                        key_terms.append({"term": term, "definition_start": rest})
    (OUT / "ch1-key-terms.json").write_text(json.dumps(key_terms, indent=1, ensure_ascii=False) + "\n")
    print(f"{len(out_units)} units, tokens {[u['tokens'] for u in out_units]}, {len(key_terms)} key terms")


if __name__ == "__main__":
    main()
