"""PyMuPDF4LLM adapter: the no-ML baseline (text layer + heuristics; no bounding boxes per block)."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import pymupdf4llm  # noqa: E402
from common import Pages, run  # noqa: E402
from markdown_items import markdown_items  # noqa: E402


def convert(pdf: Path) -> Pages:
    chunks = pymupdf4llm.to_markdown(str(pdf), page_chunks=True, show_progress=False)
    return [markdown_items(chunk["text"]) for chunk in chunks]


if __name__ == "__main__":
    run("pymupdf4llm", convert)
