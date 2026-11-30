"""Normalisation: parser items -> citable blocks and a section tree (ARCHITECTURE §5.4).

Pure functions over plain data, so every rule is unit- and property-tested without a model.
Each step exists because the Phase 1 bake-off showed parsers get it wrong (BENCHMARKS.md):

1. Page furniture: running headers, footers and page numbers, found by repetition and position,
   whatever the parser called them (every parser leaked some).
2. Printed page labels: from the PDF when present, otherwise from the page numbers in the
   furniture (the most common offset between printed number and page position).
3. Blocks: furniture dropped; paragraphs split by a page break joined back, keeping one box per
   page; end-of-line hyphenation repaired.
4. Sections: from PDF bookmarks (with the title's position on its page), else numbered
   headings, else fixed page ranges. Parser heading labels alone are too weak (F1 ~0.7).
5. Roles: front matter, body, back matter, index, bibliography, from section titles.
6. Footnotes linked to the block that references them.
7. Back-of-book index terms, parsed from index sections.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import replace

from lp_ai.parsing.types import (
    BBox,
    Block,
    BlockKind,
    OutlineEntry,
    PageInfo,
    RawItem,
    Section,
    SectionRole,
)

#: Share of the page height at the top and bottom where running headers and footers live.
FURNITURE_ZONE = 0.09
#: A repeated line is furniture when it appears on at least this many pages...
FURNITURE_MIN_PAGES = 3
#: ...and on at least this share of pages that have text.
FURNITURE_MIN_SHARE = 0.15
#: A page-number offset must explain at least this share of pages to be trusted.
PAGE_OFFSET_MIN_SHARE = 0.3
FLAT_SECTION_PAGES = 10

_WORD = re.compile(r"\S+")
_INT = re.compile(r"^\d{1,4}$")
_SENTENCE_END = re.compile(r"[.!?:;”\"’')\]]$")


def token_count(text: str) -> int:
    """Rough token estimate for budgeting (English prose is ~1.35 tokens per word)."""
    return max(1, round(len(_WORD.findall(text)) * 1.35))


def _signature(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).lower()
    text = re.sub(r"\d+", "#", text)
    return " ".join(re.findall(r"[a-z#]+", text))


def _in_zone(item: RawItem, pages: dict[int, PageInfo]) -> bool:
    if item.bbox is None or item.page not in pages:
        return False
    h = pages[item.page].height
    return item.bbox.y0 < h * FURNITURE_ZONE or item.bbox.y1 > h * (1 - FURNITURE_ZONE)


def _edge_ints(text: str) -> list[int]:
    words = text.replace("•", " ").replace("|", " ").split()
    edges = words[:1] + words[-1:] if words else []
    return [int(w) for w in edges if _INT.match(w)]


def page_number_offset(items: Sequence[RawItem], pages: dict[int, PageInfo]) -> int | None:
    """The offset between printed page numbers and page positions (printed = index + offset),
    voted by numbers at the edge of header/footer lines. None when no offset is convincing."""
    votes: Counter[int] = Counter()
    voted_pages: dict[int, set[int]] = defaultdict(set)
    for item in items:
        if not _in_zone(item, pages) or len(item.text.split()) > 14:
            continue
        for n in _edge_ints(item.text):
            offset = n - item.page
            if item.page not in voted_pages[offset]:
                voted_pages[offset].add(item.page)
                votes[offset] += 1
    if not votes:
        return None
    offset, count = votes.most_common(1)[0]
    pages_with_text = sum(1 for p in pages.values() if p.char_count > 0) or len(pages)
    return offset if count >= max(2, PAGE_OFFSET_MIN_SHARE * pages_with_text) else None


def mark_furniture(items: list[RawItem], pages: dict[int, PageInfo]) -> list[RawItem]:
    """Returns items with running headers, footers and page numbers re-labelled `furniture`."""
    zone_pages: dict[str, set[int]] = defaultdict(set)
    for item in items:
        if _in_zone(item, pages) and len(item.text.split()) <= 20:
            zone_pages[_signature(item.text)].add(item.page)
    pages_with_text = len({i.page for i in items}) or 1
    threshold = max(FURNITURE_MIN_PAGES, FURNITURE_MIN_SHARE * pages_with_text)
    repeated = {sig for sig, ps in zone_pages.items() if len(ps) >= threshold and sig}
    offset = page_number_offset(items, pages)

    out = []
    for item in items:
        if item.kind != "furniture" and _in_zone(item, pages):
            words = item.text.split()
            is_page_number = (
                offset is not None
                and len(words) <= 14
                and (item.page + offset) in _edge_ints(item.text)
            )
            bare_number = len(words) == 1 and bool(_INT.match(words[0]))
            if _signature(item.text) in repeated or is_page_number or bare_number:
                item = replace(item, kind="furniture")
        out.append(item)
    return out


def page_labels(pages: Sequence[PageInfo], items: Sequence[RawItem]) -> dict[int, str]:
    """Printed page numbers: the PDF's own labels when it has them, else derived from furniture."""
    own = {p.index: p.label for p in pages if p.label}
    if len(own) >= len(pages) // 2:
        return {k: v for k, v in own.items() if v}
    by_index = {p.index: p for p in pages}
    offset = page_number_offset(items, by_index)
    if offset is None:
        return own
    labels = dict(own)
    for p in pages:
        if p.index not in labels and p.index + offset >= 1:
            labels[p.index] = str(p.index + offset)
    return labels


_KIND_MAP: dict[str, BlockKind] = {
    "heading": "heading",
    "paragraph": "paragraph",
    "list_item": "list_item",
    "table": "table",
    "figure": "figure",
    "caption": "caption",
    "footnote": "footnote",
    "quote": "quote",
    "code": "code",
    "equation": "equation",
    "sidebar": "sidebar",
    "index": "paragraph",
}


def join_text(a: str, b: str) -> str:
    """Joins two text pieces, repairing end-of-line hyphenation ("mar-" + "keting")."""
    a, b = a.rstrip(), b.lstrip()
    if not a:
        return b
    if not b:
        return a
    if a.endswith("-") and b[:1].islower() and len(a) > 1 and a[-2].isalpha():
        return a[:-1] + b
    return f"{a} {b}"


#: Running text that can continue across a page break (a list item can, as well as a paragraph).
_FLOWING = frozenset({"paragraph", "list_item"})


def build_blocks(items: Sequence[RawItem]) -> list[Block]:
    """Blocks in reading order, without furniture. Text that continues on the next page (marked
    by the parser, or a paragraph or list item that stops mid-sentence and resumes in lowercase at
    the top of the next page) becomes one block with a box on each page."""
    blocks: list[Block] = []
    last_body: Block | None = None
    for item in items:
        if item.kind == "furniture" or not item.text.strip():
            continue
        kind = _KIND_MAP[item.kind]
        bbox = [item.bbox] if item.bbox else []
        continues = item.joins_previous or (
            last_body is not None
            and kind in _FLOWING
            and last_body.kind in _FLOWING
            and item.page == last_body.page_end + 1
            and not _SENTENCE_END.search(last_body.text.rstrip())
            and item.text.lstrip()[:1].islower()
            and blocks
            and blocks[-1] is last_body
        )
        if continues and last_body is not None:
            last_body.text = join_text(last_body.text, item.text)
            last_body.bboxes.extend(bbox)
            last_body.ocr = last_body.ocr or item.ocr
            continue
        block = Block(
            ordinal=len(blocks),
            kind=kind,
            text=" ".join(item.text.split()),
            section=-1,
            bboxes=bbox,
            ocr=item.ocr,
            ocr_confidence=item.ocr_confidence,
        )
        blocks.append(block)
        last_body = block if kind in _FLOWING else None
    for b in blocks:
        b.text = " ".join(b.text.split())
        b.token_count = token_count(b.text)
    return blocks


_NUMBERED = re.compile(r"^(\d+(?:\.\d+){0,3})\.?\s+\S")
_TOP_LEVEL = re.compile(r"^(chapter|part|unit|book|appendix)\b", re.I)


def _heading_level(title: str) -> int:
    m = _NUMBERED.match(title)
    if m:
        return min(4, m.group(1).count(".") + 1)
    return 1 if _TOP_LEVEL.match(title) else 2


def _norm_title(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", unicodedata.normalize("NFKC", text).lower()))


def build_sections(
    blocks: list[Block], outline: Sequence[OutlineEntry], pages: Sequence[PageInfo]
) -> list[Section]:
    """Builds the section tree and assigns every block to a section (mutates `block.section`).

    Start positions come from the PDF bookmarks (page + y, or the matching heading block on that
    page); without bookmarks, from heading blocks with numbering-based levels; without either,
    from fixed page ranges. Content before the first section goes to a "Front matter" section.
    """
    last_page = max((p.index for p in pages), default=0)
    starts: list[tuple[int, float, int, str]] = []  # (page, y, level, title)
    if outline:
        min_level = min(e.level for e in outline)
        for entry in outline:
            y = entry.y if entry.y is not None else _heading_y(blocks, entry.page, entry.title)
            starts.append((entry.page, y, entry.level - min_level + 1, entry.title))
    else:
        # Numbered headings ("1.2 …") and "Chapter …" set the level; an unnumbered heading
        # ("Learning Outcomes") nests one level below the last numbered one.
        numbered_level = 0
        for b in blocks:
            if b.kind == "heading" and b.bboxes and len(b.text) <= 160:
                if _NUMBERED.match(b.text) or _TOP_LEVEL.match(b.text):
                    level = _heading_level(b.text)
                    numbered_level = level
                else:
                    level = min(4, numbered_level + 1) if numbered_level else 2
                starts.append((b.page_start, b.bboxes[0].y0, level, b.text))
    if not starts:
        starts = [
            (p, 0.0, 1, f"Pages {p + 1}–{min(p + FLAT_SECTION_PAGES, last_page + 1)}")
            for p in range(0, last_page + 1, FLAT_SECTION_PAGES)
        ]
    starts.sort(key=lambda s: (s[0], s[1]))
    if (
        blocks
        and blocks[0].bboxes
        and (blocks[0].page_start, blocks[0].bboxes[0].y0) < (starts[0][0], starts[0][1] - 2)
    ):
        starts.insert(0, (0, -1.0, 1, "Front matter"))

    sections: list[Section] = []
    stack: list[Section] = []
    for page, _y, level, title in starts:
        while stack and stack[-1].level >= level:
            stack.pop()
        parent = stack[-1] if stack else None
        section = Section(
            ordinal=len(sections),
            level=level,
            title=title,
            path=[*(parent.path if parent else []), title],
            role="body",
            page_start=page,
            page_end=page,
            parent=parent.ordinal if parent else None,
        )
        sections.append(section)
        stack.append(section)

    # Assign each block to the last section that starts at or before it.
    keys = [(s[0], s[1] - 2.0) for s in starts]  # 2 pt tolerance for the heading's own box
    current = 0
    for block in blocks:
        pos = (block.page_start, block.bboxes[0].y0 if block.bboxes else 0.0)
        while current + 1 < len(keys) and keys[current + 1] <= pos:
            current += 1
        block.section = current
    # A section ends where the next one at the same or a higher level starts.
    for i, s in enumerate(sections):
        nxt = next((t for t in sections[i + 1 :] if t.level <= s.level), None)
        s.page_end = max(s.page_start, (nxt.page_start if nxt else last_page))
    return sections


def _heading_y(blocks: Sequence[Block], page: int, title: str) -> float:
    want = _norm_title(title)
    for b in blocks:
        if b.page_start == page and b.bboxes and _norm_title(b.text) == want:
            return b.bboxes[0].y0
    return 0.0


_ROLE_PATTERNS: list[tuple[SectionRole, re.Pattern[str]]] = [
    ("index", re.compile(r"^(subject |name |general )?index$", re.I)),
    (
        "bibliography",
        re.compile(
            r"^(references|bibliography|works cited|sources|further reading|notes and references)$",
            re.I,
        ),
    ),
    (
        "front_matter",
        re.compile(
            r"^(contents|table of contents|preface|foreword|acknowledg(e)?ments?|copyright|dedication|"
            r"about (this book|openstax|the authors?)|front matter|praise for .*|title page|epigraph)$",
            re.I,
        ),
    ),
    (
        "back_matter",
        re.compile(
            r"^(appendix\b.*|glossary|endnotes|notes|about the authors?|afterword|colophon|answer key)$",
            re.I,
        ),
    ),
]


def assign_roles(sections: list[Section]) -> None:
    """Front matter, body, back matter, index, bibliography (mutates `section.role`). Children
    inherit their parent's role unless their own title says otherwise."""
    for s in sections:
        title = re.sub(r"^\d+(\.\d+)*\s+", "", s.title.strip())
        own = next((role for role, pat in _ROLE_PATTERNS if pat.match(title)), None)
        parent_role = sections[s.parent].role if s.parent is not None else "body"
        s.role = own or parent_role


_FOOTNOTE_MARK = re.compile(r"^\s*(\d{1,3}|[*†‡§])[.)]?\s+")


def link_footnotes(blocks: list[Block]) -> int:
    """Links footnote blocks to the block on the same page that carries their marker. Returns how
    many were linked."""
    linked = 0
    for fn in blocks:
        if fn.kind != "footnote":
            continue
        m = _FOOTNOTE_MARK.match(fn.text)
        if not m:
            continue
        mark = re.escape(m.group(1))
        ref = re.compile(rf"[^\d\s]{mark}(?=[\s,.;:)]|$)")
        candidates = [
            b
            for b in blocks
            if b is not fn
            and b.kind != "footnote"
            and fn.page_start in {bb.page for bb in b.bboxes}
            and ref.search(b.text)
        ]
        if candidates:
            fn.footnote_of = candidates[-1].ordinal
            linked += 1
    return linked


_LOCATOR = r"(?:[ivxlcdm]+|\d{1,4})(?:\s*[–-]\s*\d{1,4})?"
_INDEX_ENTRY = re.compile(
    rf"([A-Za-z][^,\d]{{0,80}}?)[,\s]+({_LOCATOR}(?:\s*,\s*{_LOCATOR})*)(?=\s|$)"
)


def parse_index_terms(texts: Iterable[str], limit: int = 20_000) -> dict[str, list[str]]:
    """Back-of-book index entries ("positioning, 12, 45–47") -> term: page labels."""
    terms: dict[str, list[str]] = {}
    for text in texts:
        for m in _INDEX_ENTRY.finditer(text):
            term = " ".join(m.group(1).split()).strip(" .;:")
            if len(term) < 2 or term.lower() in {"see", "see also"}:
                continue
            refs = [r.strip().replace(" ", "") for r in m.group(2).split(",") if r.strip()]
            terms.setdefault(term, [])
            for r in refs:
                if r not in terms[term]:
                    terms[term].append(r)
            if len(terms) >= limit:
                return terms
    return terms


def apply_page_labels(blocks: list[Block], labels: dict[int, str]) -> None:
    for b in blocks:
        b.page_label = labels.get(b.page_start)


__all__ = [
    "BBox",
    "apply_page_labels",
    "assign_roles",
    "build_blocks",
    "build_sections",
    "join_text",
    "link_footnotes",
    "mark_furniture",
    "page_labels",
    "page_number_offset",
    "parse_index_terms",
    "token_count",
]
