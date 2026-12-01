"""OCR fallback for pages where the layout pipeline extracts no text (ADR-011): photographed
notes, text inside a full-page image. RapidOCR measured best on handwriting in Spike C (0.65)."""

from __future__ import annotations

from pathlib import Path
from statistics import mean
from typing import Any

from lp_ai.parsing.pdf import render_page
from lp_ai.parsing.types import BBox, RawItem

DPI = 300
#: Lines closer than this (in points) are grouped into one paragraph.
LINE_GAP_PT = 14.0


class RapidOcrFallback:
    def __init__(self) -> None:
        from rapidocr import RapidOCR

        self._engine: Any = RapidOCR()

    def page_items(self, pdf: Path, page: int) -> list[RawItem]:
        image = render_page(pdf, page, DPI)
        out = self._engine(image)
        if not out.txts:
            return []
        scale = 72 / DPI
        lines = []
        for text, score, box in zip(out.txts, out.scores, out.boxes, strict=True):
            # RapidOCR returns NumPy values; plain floats keep checkpoints JSON-serialisable.
            xs = [float(p[0]) * scale for p in box]
            ys = [float(p[1]) * scale for p in box]
            lines.append((min(ys), max(ys), min(xs), max(xs), str(text), float(score)))
        lines.sort()
        items: list[RawItem] = []
        group: list[tuple[float, float, float, float, str, float]] = []

        def flush() -> None:
            if not group:
                return
            items.append(
                RawItem(
                    kind="paragraph",
                    text=" ".join(g[4] for g in group),
                    page=page,
                    bbox=BBox(
                        page,
                        min(g[2] for g in group),
                        group[0][0],
                        max(g[3] for g in group),
                        group[-1][1],
                    ),
                    ocr=True,
                    ocr_confidence=round(mean(g[5] for g in group), 3),
                )
            )
            group.clear()

        for line in lines:
            if group and line[0] - group[-1][1] > LINE_GAP_PT:
                flush()
            group.append(line)
        flush()
        return items
