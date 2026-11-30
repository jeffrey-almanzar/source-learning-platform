"""Docling adapter (default layout + TableFormer pipeline; Apple Vision OCR where text is missing)."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from common import Item, Pages, item, run  # noqa: E402
from docling.datamodel.base_models import InputFormat  # noqa: E402
from docling.datamodel.pipeline_options import OcrMacOptions, PdfPipelineOptions  # noqa: E402
from docling.document_converter import DocumentConverter, PdfFormatOption  # noqa: E402
from docling_core.types.doc import ContentLayer, DocItemLabel, TableItem, TextItem  # noqa: E402

KINDS = {
    DocItemLabel.TITLE: "heading",
    DocItemLabel.SECTION_HEADER: "heading",
    DocItemLabel.TEXT: "body",
    DocItemLabel.PARAGRAPH: "body",
    DocItemLabel.LIST_ITEM: "list_item",
    DocItemLabel.CAPTION: "caption",
    DocItemLabel.FOOTNOTE: "footnote",
    DocItemLabel.FORMULA: "equation",
    DocItemLabel.PAGE_HEADER: "furniture",
    DocItemLabel.PAGE_FOOTER: "furniture",
    DocItemLabel.PICTURE: "picture",
    DocItemLabel.TABLE: "table",
    DocItemLabel.HANDWRITTEN_TEXT: "body",
    DocItemLabel.DOCUMENT_INDEX: "table",
}

options = PdfPipelineOptions(ocr_options=OcrMacOptions(lang=["en-US"]))
converter = DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)})


def convert(pdf: Path) -> Pages:
    doc = converter.convert(pdf).document
    pages: Pages = [[] for _ in range(len(doc.pages))]
    layers = {ContentLayer.BODY, ContentLayer.FURNITURE}
    for node, _level in doc.iterate_items(included_content_layers=layers):
        if not node.prov:
            continue
        kind = KINDS.get(node.label, "other")
        # Docling joins a paragraph that continues across a page break into one item with one
        # provenance entry (page, bbox, character span) per page. Split it back per page, so
        # each page's text and box are scored where they really are.
        for prov in node.prov:
            page_h = doc.pages[prov.page_no].size.height
            bbox = prov.bbox.to_top_left_origin(page_h)
            box = [round(bbox.l, 1), round(bbox.t, 1), round(bbox.r, 1), round(bbox.b, 1)]
            entry: Item
            if isinstance(node, TableItem):
                rows = [[cell.text for cell in row] for row in node.data.grid]
                entry = item("table", " ".join(" ".join(r) for r in rows), box, rows)
            elif isinstance(node, TextItem):
                text = node.text
                if len(node.prov) > 1:
                    start, end = prov.charspan
                    text = node.orig[start:end] if node.orig else text[start:end]
                entry = item(kind, text, box)
            else:
                entry = item(kind, "", box)
            pages[prov.page_no - 1].append(entry)
    return pages


if __name__ == "__main__":
    run("docling", convert)
