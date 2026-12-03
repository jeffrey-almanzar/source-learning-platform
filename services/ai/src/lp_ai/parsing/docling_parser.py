"""Docling as the layout parser (ADR-010), behind a small interface so it can be swapped or mixed.

Docling joins a paragraph that continues across a page break into one item with one provenance
entry (page, box, character span) per page. We split it back into per-page pieces marked
`joins_previous`, so normalisation keeps one box per page (found in the Phase 1 bake-off).
"""

from __future__ import annotations

import gc
import platform
from pathlib import Path
from typing import Any, Protocol

from lp_ai.parsing.types import BBox, ItemKind, RawItem


class DocumentParser(Protocol):
    name: str

    def parse_pages(self, pdf: Path, first: int, last: int) -> list[RawItem]:
        """Items for 0-based pages first..last (inclusive), in reading order."""
        ...

    def close(self) -> None: ...


_LABELS: dict[str, ItemKind] = {
    "title": "heading",
    "section_header": "heading",
    "text": "paragraph",
    "paragraph": "paragraph",
    "list_item": "list_item",
    "caption": "caption",
    "footnote": "footnote",
    "formula": "equation",
    "page_header": "furniture",
    "page_footer": "furniture",
    "picture": "figure",
    "chart": "figure",
    "table": "table",
    "code": "code",
    "handwritten_text": "paragraph",
    "document_index": "index",
    "reference": "paragraph",
}


class DoclingParser:
    """Docling's standard PDF pipeline: layout model, TableFormer, and OCR where text is missing
    (Apple Vision on macOS, RapidOCR elsewhere; ADR-011)."""

    name = "docling"

    def __init__(self, *, full_page_ocr: bool = False) -> None:
        """`full_page_ocr` ignores the PDF's text layer and OCRs whole pages: for scans whose
        embedded OCR text is of unknown quality (PageInfo.ocr_text_layer)."""
        from docling.datamodel.base_models import InputFormat
        from docling.datamodel.pipeline_options import (
            OcrMacOptions,
            OcrMode,
            PdfPipelineOptions,
            RapidOcrOptions,
        )
        from docling.document_converter import DocumentConverter, PdfFormatOption

        mode = OcrMode.FULL_PAGE if full_page_ocr else OcrMode.DEFAULT
        ocr: Any = (
            OcrMacOptions(lang=["en-US"], mode=mode)
            if platform.system() == "Darwin"
            else RapidOcrOptions(mode=mode)
        )
        self.name = "docling-full-page-ocr" if full_page_ocr else "docling"
        options = PdfPipelineOptions(ocr_options=ocr)
        self._converter: Any = DocumentConverter(
            format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)}
        )

    def parse_pages(self, pdf: Path, first: int, last: int) -> list[RawItem]:
        from docling_core.types.doc.common.content_layer import ContentLayer
        from docling_core.types.doc.items.table.table import TableItem
        from docling_core.types.doc.items.text import TextItem

        doc = self._converter.convert(pdf, page_range=(first + 1, last + 1)).document
        items: list[RawItem] = []
        for node, _level in doc.iterate_items(
            included_content_layers={ContentLayer.BODY, ContentLayer.FURNITURE}
        ):
            if not getattr(node, "prov", None):
                continue
            kind = _LABELS.get(str(node.label.value), "paragraph")
            if isinstance(node, TableItem):
                rows = [[cell.text for cell in row] for row in node.data.grid]
                text = "\n".join(
                    " | ".join(c.strip() for c in row)
                    for row in rows
                    if any(c.strip() for c in row)
                )
            elif isinstance(node, TextItem):
                text = node.text
            else:
                text = ""
            level = getattr(node, "level", None)
            for i, prov in enumerate(node.prov):
                page_h = doc.pages[prov.page_no].size.height
                box = prov.bbox.to_top_left_origin(page_h)
                piece = text
                if len(node.prov) > 1 and isinstance(node, TextItem):
                    start, end = prov.charspan
                    piece = (node.orig or text)[start:end]
                items.append(
                    RawItem(
                        kind=kind,
                        text=piece,
                        page=prov.page_no - 1,
                        bbox=BBox(prov.page_no - 1, box.l, box.t, box.r, box.b),
                        joins_previous=i > 0,
                        level=level if isinstance(level, int) else None,
                    )
                )
        return items

    def close(self) -> None:
        """Releases the layout and OCR models (ADR-008: one model in memory at a time)."""
        self._converter = None
        gc.collect()
        try:
            import torch

            if torch.backends.mps.is_available():
                torch.mps.empty_cache()
        except Exception:  # noqa: S110  # best-effort memory release
            pass
