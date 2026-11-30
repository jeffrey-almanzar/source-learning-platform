"""Marker adapter (Surya layout + OCR models), JSON renderer so blocks keep their type and box."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).parent))

from common import Item, Pages, item, run  # noqa: E402
from marker.converters.pdf import PdfConverter  # noqa: E402
from marker.models import create_model_dict  # noqa: E402
from marker.renderers.json import JSONOutput  # noqa: E402
from run_marker_html import table_rows, text_of  # noqa: E402

KINDS = {
    "SectionHeader": "heading",
    "Text": "body",
    "TextInlineMath": "body",
    "Handwriting": "body",
    "ListItem": "list_item",
    "Caption": "caption",
    "Footnote": "footnote",
    "Equation": "equation",
    "PageHeader": "furniture",
    "PageFooter": "furniture",
    "Picture": "picture",
    "Figure": "picture",
    "Table": "table",
    "TableOfContents": "table",
    "Code": "body",
    "Reference": "other",
}
GROUPS = {"ListGroup", "FigureGroup", "TableGroup", "PictureGroup", "ComplexRegion", "Form"}

converter = PdfConverter(artifact_dict=create_model_dict(), renderer="marker.renderers.json.JSONRenderer")


def walk(block: Any, out: list[Item]) -> None:
    kind_name = block.block_type
    if kind_name in GROUPS and block.children:
        for child in block.children:
            walk(child, out)
        return
    x0, y0, x1, y1 = block.bbox
    box = [round(x0, 1), round(y0, 1), round(x1, 1), round(y1, 1)]
    kind = KINDS.get(kind_name, "other")
    if kind == "table":
        rows = table_rows(block.html)
        out.append(item("table", " ".join(" ".join(r) for r in rows) or text_of(block.html), box, rows))
    else:
        out.append(item(kind, text_of(block.html), box))


def convert(pdf: Path) -> Pages:
    rendered: JSONOutput = converter(str(pdf))
    pages: Pages = []
    for page in rendered.children:
        items: list[Item] = []
        for block in page.children or []:
            walk(block, items)
        pages.append(items)
    return pages


if __name__ == "__main__":
    run("marker", convert)
