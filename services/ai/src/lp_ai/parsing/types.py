"""Plain data passed between the parsing steps. Coordinates are PDF points, top-left origin."""

from dataclasses import dataclass, field
from typing import Literal

ItemKind = Literal[
    "heading", "paragraph", "list_item", "table", "figure", "caption", "footnote", "quote",
    "code", "equation", "sidebar", "furniture", "index",
]  # fmt: skip
BlockKind = Literal[
    "paragraph", "heading", "list_item", "table", "figure", "caption", "footnote", "quote",
    "code", "equation", "sidebar",
]  # fmt: skip
SectionRole = Literal["front_matter", "body", "back_matter", "index", "bibliography"]


@dataclass(frozen=True, slots=True)
class BBox:
    page: int
    x0: float
    y0: float
    x1: float
    y1: float

    def as_json(self) -> dict[str, float | int]:
        return {
            "page": self.page,
            "x0": round(self.x0, 1),
            "y0": round(self.y0, 1),
            "x1": round(self.x1, 1),
            "y1": round(self.y1, 1),
        }


@dataclass(slots=True)
class RawItem:
    """One layout item from the parser, on one page, in reading order.

    `joins_previous` marks the second (third, …) piece of a paragraph that the parser joined
    across a page break: normalisation turns the pieces back into one block with several boxes.
    """

    kind: ItemKind
    text: str
    page: int
    bbox: BBox | None
    joins_previous: bool = False
    level: int | None = None  # heading level when the parser knows it
    ocr: bool = False
    ocr_confidence: float | None = None


@dataclass(frozen=True, slots=True)
class PageInfo:
    index: int
    width: float
    height: float
    label: str | None
    char_count: int  # characters in the PDF's own text layer
    #: The text layer is invisible OCR text over a full-page scan (a library's or a scanner's
    #: OCR). Its quality is unknown, so the page is OCR'd again (Spike C: 0.963 -> 0.991).
    ocr_text_layer: bool = False

    @property
    def has_text_layer(self) -> bool:
        return self.char_count >= 50


@dataclass(frozen=True, slots=True)
class OutlineEntry:
    """A PDF bookmark: title, depth (0 = top) and where it points."""

    title: str
    level: int
    page: int
    y: float | None  # top-left y of the destination, when the bookmark has one


@dataclass(slots=True)
class Section:
    ordinal: int
    level: int  # 1 = top
    title: str
    path: list[str]
    role: SectionRole
    page_start: int
    page_end: int
    parent: int | None  # ordinal of the parent section


@dataclass(slots=True)
class Block:
    ordinal: int
    kind: BlockKind
    text: str
    section: int  # ordinal of its section
    bboxes: list[BBox]
    page_label: str | None = None
    ocr: bool = False
    ocr_confidence: float | None = None
    footnote_of: int | None = None  # ordinal of the block that references this footnote
    token_count: int = 0

    @property
    def page_start(self) -> int:
        return min(b.page for b in self.bboxes)

    @property
    def page_end(self) -> int:
        return max(b.page for b in self.bboxes)


@dataclass(slots=True)
class ParseResult:
    blocks: list[Block]
    sections: list[Section]
    index_terms: dict[str, list[str]]
    page_labels: dict[int, str]
    metrics: dict[str, object] = field(default_factory=dict)
