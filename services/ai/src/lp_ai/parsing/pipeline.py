"""Parses a whole book in page batches, with a checkpoint per batch, then normalises it.

A 600-page book parses in a few minutes (BENCHMARKS.md), but a crash at page 412 should not
cost the first 400 pages: each batch's items are written to the checkpoint directory, and a
retry reuses them (ARCHITECTURE §6.4).
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from dataclasses import asdict
from pathlib import Path

from lp_ai.parsing import normalize as norm
from lp_ai.parsing.docling_parser import DocumentParser
from lp_ai.parsing.ocr import RapidOcrFallback
from lp_ai.parsing.pdf import PdfFacts, boxes_without_text_layer
from lp_ai.parsing.types import BBox, PageInfo, ParseResult, RawItem
from lp_ai.pipeline.errors import NO_TEXT, PipelineError
from lp_ai.worker.blocking import run_blocking

Progress = Callable[[float], Awaitable[None]]
Checkpoint = Callable[[], None]


def _load_batch(path: Path) -> list[RawItem] | None:
    if not path.exists():
        return None
    data = json.loads(path.read_text())
    return [RawItem(**{**d, "bbox": BBox(**d["bbox"]) if d["bbox"] else None}) for d in data]


def _save_batch(path: Path, items: list[RawItem]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps([asdict(i) for i in items], ensure_ascii=False))
    tmp.replace(path)  # atomic: a crash never leaves a half-written checkpoint


async def parse_book(
    pdf: Path,
    facts: PdfFacts,
    *,
    parser_factory: Callable[[], DocumentParser],
    ocr_factory: Callable[[], RapidOcrFallback],
    checkpoint_dir: Path,
    batch_pages: int = 25,
    progress: Progress | None = None,
    checkpoint: Checkpoint | None = None,
    reocr_parser_factory: Callable[[], DocumentParser] | None = None,
) -> ParseResult:
    """`reocr_parser_factory`, when given, parses pages whose text layer is someone else's OCR
    (PageInfo.ocr_text_layer) with full-page OCR instead of trusting that layer."""
    items: list[RawItem] = []
    parsers: dict[bool, DocumentParser] = {}
    factories = {False: parser_factory, True: reocr_parser_factory or parser_factory}
    reocr = {p.index for p in facts.pages if p.ocr_text_layer} if reocr_parser_factory else set()
    reused = 0
    try:
        for first in range(0, facts.page_count, batch_pages):
            last = min(first + batch_pages, facts.page_count) - 1
            path = checkpoint_dir / f"batch-{first:05d}.json"
            batch = _load_batch(path)
            if batch is None:
                batch = []
                # Contiguous runs of pages that need the same parser.
                start = first
                for page in range(first, last + 1):
                    if page == last or (page + 1 in reocr) != (page in reocr):
                        kind = start in reocr
                        if kind not in parsers:
                            parsers[kind] = await run_blocking(factories[kind])
                        batch += await run_blocking(parsers[kind].parse_pages, pdf, start, page)
                        start = page + 1
                for item in batch:
                    if item.page in reocr:
                        item.ocr = True
                _save_batch(path, batch)
            else:
                reused += 1
            items.extend(batch)
            if checkpoint:
                checkpoint()
            if progress:
                await progress(90 * (last + 1) / facts.page_count)
    finally:
        for parser in parsers.values():
            parser.close()

    # Pages the layout pipeline left empty but whose PDF has no text layer either: photographed
    # notes, full-page images of text. A second OCR pass (ADR-011).
    with_text = {i.page for i in items if i.kind != "furniture" and i.text.strip()}
    empty = [p.index for p in facts.pages if p.index not in with_text and not p.has_text_layer]
    ocr_pages = 0
    if empty:
        ocr = await run_blocking(ocr_factory)
        for page in empty:
            found = await run_blocking(ocr.page_items, pdf, page)
            if found:
                ocr_pages += 1
                items.extend(found)
            if checkpoint:
                checkpoint()
        items.sort(key=lambda i: (i.page,))  # stable: keeps reading order within a page

    # Text from pages without a text layer came from OCR (Docling's, or the fallback above), and
    # so did text inside images on normal pages (a title drawn as a picture): no text-layer
    # characters under its box. Citations from OCR text are marked as such (ADR-011).
    scanned = {p.index for p in facts.pages if not p.has_text_layer}
    candidates = [
        i for i in items if i.page not in scanned and i.bbox and i.text.strip() and not i.ocr
    ]
    image_text = await run_blocking(
        boxes_without_text_layer,
        pdf,
        [(i.page, i.bbox.x0, i.bbox.y0, i.bbox.x1, i.bbox.y1) for i in candidates if i.bbox],
    )
    for n, item in enumerate(candidates):
        if n in image_text:
            item.ocr = True
    for item in items:
        if item.page in scanned:
            item.ocr = True

    if not any(i.kind != "furniture" and i.text.strip() for i in items):
        raise PipelineError(NO_TEXT, "no page produced any text, even with OCR")
    if progress:
        await progress(95)
    return normalize_items(
        items,
        facts.pages,
        facts,
        metrics_extra={
            "batches_reused": reused,
            "ocr_fallback_pages": ocr_pages,
            "reocr_pages": len(reocr),
        },
    )


def normalize_items(
    items: list[RawItem],
    pages: list[PageInfo],
    facts: PdfFacts,
    *,
    metrics_extra: dict[str, object] | None = None,
) -> ParseResult:
    by_index = {p.index: p for p in pages}
    marked = norm.mark_furniture(items, by_index)
    labels = norm.page_labels(pages, marked)
    blocks = norm.build_blocks(marked)
    sections = norm.build_sections(blocks, facts.outline, pages)
    norm.assign_roles(sections)
    linked = norm.link_footnotes(blocks)
    norm.apply_page_labels(blocks, labels)
    index_texts = [b.text for b in blocks if sections[b.section].role == "index"]
    index_terms = norm.parse_index_terms(index_texts)
    metrics: dict[str, object] = {
        "pages": len(pages),
        "items": len(items),
        "furniture_removed": sum(1 for i in marked if i.kind == "furniture"),
        "blocks": len(blocks),
        "cross_page_blocks": sum(1 for b in blocks if b.page_end > b.page_start),
        "sections": len(sections),
        "section_source": "bookmarks" if facts.outline else "headings_or_pages",
        "footnotes_linked": linked,
        "index_terms": len(index_terms),
        "pages_with_label": len(labels),
        "ocr_blocks": sum(1 for b in blocks if b.ocr),
        **(metrics_extra or {}),
    }
    return ParseResult(
        blocks=blocks,
        sections=sections,
        index_terms=index_terms,
        page_labels=labels,
        metrics=metrics,
    )
