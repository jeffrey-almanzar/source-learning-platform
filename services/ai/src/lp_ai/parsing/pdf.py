"""Opening and inspecting PDFs with pdfium (no ML): encryption, pages, labels, outline, metadata.
Runs before any parser so bad inputs fail fast with a clear error (ARCHITECTURE §5.1)."""

import functools
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c
from docling.utils.locks import pypdfium2_lock

from lp_ai.parsing.types import OutlineEntry, PageInfo
from lp_ai.pipeline.errors import SOURCE_CORRUPT, SOURCE_ENCRYPTED, PipelineError


@dataclass(frozen=True, slots=True)
class PdfFacts:
    page_count: int
    pages: list[PageInfo]
    outline: list[OutlineEntry]
    metadata: dict[str, str]

    @property
    def text_layer_pages(self) -> int:
        return sum(p.has_text_layer for p in self.pages)


def serialized[**P, R](fn: Callable[P, R]) -> Callable[P, R]:
    """PDFium is not thread-safe, and the worker runs stages in threads: two books parsing at
    once crashed the process (SIGBUS). Every PDFium call here takes the lock Docling takes for
    its own PDFium calls, so ours and Docling's never overlap."""

    @functools.wraps(fn)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        with pypdfium2_lock:
            return fn(*args, **kwargs)

    return wrapper


def open_pdf(path: Path) -> pdfium.PdfDocument:
    """Opens a PDF. A file that needs a password is refused, never cracked (ADR-024)."""
    try:
        return pdfium.PdfDocument(path)
    except pdfium.PdfiumError as exc:
        message = str(exc).lower()
        if "password" in message or "security" in message:
            raise PipelineError(
                SOURCE_ENCRYPTED,
                "the PDF is password-protected; upload a copy that opens without a password",
            ) from exc
        raise PipelineError(SOURCE_CORRUPT, f"not a readable PDF: {exc}") from exc


#: An image covering at least this share of the page makes it a scanned page.
SCAN_IMAGE_SHARE = 0.7


def has_ocr_text_layer(page: Any) -> bool:
    """A full-page image with only invisible text on top: a scan someone already OCR'd."""
    width, height = page.get_size()
    image_share = 0.0
    visible = invisible = 0
    for obj in page.get_objects(
        filter=[pdfium_c.FPDF_PAGEOBJ_IMAGE, pdfium_c.FPDF_PAGEOBJ_TEXT], max_depth=2
    ):
        if obj.type == pdfium_c.FPDF_PAGEOBJ_IMAGE:
            left, bottom, right, top = obj.get_bounds()
            image_share = max(image_share, (right - left) * (top - bottom) / (width * height))
        elif (
            pdfium_c.FPDFTextObj_GetTextRenderMode(obj.raw)
            == pdfium_c.FPDF_TEXTRENDERMODE_INVISIBLE
        ):
            invisible += 1
        else:
            visible += 1
    return image_share >= SCAN_IMAGE_SHARE and invisible > 0 and visible == 0


@serialized
def inspect_pdf(path: Path) -> PdfFacts:
    pdf = open_pdf(path)
    try:
        pages = []
        for i in range(len(pdf)):
            page = pdf[i]
            width, height = page.get_size()
            text = page.get_textpage()
            chars = text.count_chars()
            pages.append(
                PageInfo(
                    index=i,
                    width=width,
                    height=height,
                    label=pdf.get_page_label(i) or None,
                    char_count=chars,
                    ocr_text_layer=chars > 0 and has_ocr_text_layer(page),
                )
            )
            text.close()
            page.close()
        outline = []
        for mark in pdf.get_toc(max_depth=4):
            dest = mark.get_dest()
            index = dest.get_index() if dest else None
            if index is None or not mark.get_title().strip():
                continue
            y = None
            if dest is not None:
                _mode, view = dest.get_view()
                if len(view) >= 2 and view[1]:
                    y = pages[index].height - float(view[1])  # bottom-left -> top-left origin
            outline.append(
                OutlineEntry(
                    title=" ".join(mark.get_title().split()), level=mark.level, page=index, y=y
                )
            )
        metadata = {k: v for k, v in pdf.get_metadata_dict().items() if v}
        return PdfFacts(page_count=len(pdf), pages=pages, outline=outline, metadata=metadata)
    finally:
        pdf.close()


@serialized
def boxes_without_text_layer(
    path: Path, boxes: list[tuple[int, float, float, float, float]]
) -> set[int]:
    """Indexes of boxes (page, x0, y0, x1, y1; top-left origin) with no text-layer characters
    inside: their text came from OCR of an image, even on a page that has a text layer."""
    pdf = open_pdf(path)
    empty: set[int] = set()
    try:
        pages: dict[int, tuple[Any, float]] = {}
        for i, (page_no, x0, y0, x1, y1) in enumerate(boxes):
            if page_no not in pages:
                page = pdf[page_no]
                pages[page_no] = (page.get_textpage(), page.get_height())
            text, height = pages[page_no]
            if not text.get_text_bounded(x0, height - y1, x1, height - y0).strip():
                empty.add(i)
        for text, _h in pages.values():
            text.close()
    finally:
        pdf.close()
    return empty


@serialized
def render_page(path: Path, index: int, dpi: int = 300):  # type: ignore[no-untyped-def]
    """Page image for OCR (PIL image)."""
    pdf = open_pdf(path)
    try:
        return pdf[index].render(scale=dpi / 72).to_pil().convert("RGB")
    finally:
        pdf.close()
