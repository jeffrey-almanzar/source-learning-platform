"""Turn a page of Markdown (PyMuPDF4LLM, Marker's markdown fallback) into normalised items."""

from __future__ import annotations

import re

from common import Item, item

TABLE_SEP = re.compile(r"^\|?\s*:?-{2,}")


def markdown_items(md: str) -> list[Item]:
    items: list[Item] = []
    para: list[str] = []
    table: list[list[str]] = []

    def flush() -> None:
        nonlocal para, table
        if para:
            items.append(item("body", " ".join(para)))
            para = []
        if table:
            items.append(item("table", " ".join(" ".join(r) for r in table), None, table))
            table = []

    for raw in md.splitlines():
        line = raw.strip()
        if not line or line.startswith("<!--"):
            flush()
            continue
        if line.startswith("|"):
            if para:
                flush()
            if not TABLE_SEP.match(line):
                table.append([c.strip() for c in line.strip("|").split("|")])
            continue
        if table:
            flush()
        if line.startswith("#"):
            flush()
            items.append(item("heading", line.lstrip("#").strip()))
        elif re.match(r"^([-*+•]|\d+[.)])\s+", line):
            flush()
            items.append(item("list_item", line))
        elif line.startswith(">"):
            flush()
            items.append(item("quote", line.lstrip("> ")))
        elif line.startswith("![") or line.startswith("**==>"):
            flush()
            items.append(item("picture", ""))
        else:
            para.append(line)
    flush()
    return items
