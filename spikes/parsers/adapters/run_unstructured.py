"""Unstructured adapter: `hi_res` strategy (layout detection model + Tesseract OCR), tables inferred."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from common import Item, Pages, item, run  # noqa: E402
from run_marker_html import table_rows  # noqa: E402
from unstructured.partition.pdf import partition_pdf  # noqa: E402

KINDS = {
    "Title": "heading",
    "NarrativeText": "body",
    "Text": "body",
    "UncategorizedText": "body",
    "ListItem": "list_item",
    "FigureCaption": "caption",
    "Footnote": "footnote",
    "Formula": "equation",
    "Header": "furniture",
    "Footer": "furniture",
    "PageNumber": "furniture",
    "Image": "picture",
    "Table": "table",
    "Address": "body",
    "EmailAddress": "body",
}


def convert(pdf: Path) -> Pages:
    elements = partition_pdf(
        filename=str(pdf), strategy="hi_res", infer_table_structure=True, languages=["eng"]
    )
    by_page: dict[int, list[Item]] = {}
    for el in elements:
        meta = el.metadata
        page = (meta.page_number or 1) - 1
        box = None
        if meta.coordinates and meta.coordinates.points:
            xs = [p[0] for p in meta.coordinates.points]
            ys = [p[1] for p in meta.coordinates.points]
            box = [round(min(xs), 1), round(min(ys), 1), round(max(xs), 1), round(max(ys), 1)]
        kind = KINDS.get(el.category, "other")
        if kind == "table" and meta.text_as_html:
            by_page.setdefault(page, []).append(item("table", el.text, box, table_rows(meta.text_as_html)))
        else:
            by_page.setdefault(page, []).append(item(kind, el.text, box))
    n = max(by_page) + 1 if by_page else 0
    return [by_page.get(i, []) for i in range(n)]


if __name__ == "__main__":
    run("unstructured", convert)
