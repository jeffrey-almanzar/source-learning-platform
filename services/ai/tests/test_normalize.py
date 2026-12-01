"""Normalisation rules (lp_ai.parsing.normalize): examples for each rule, plus property tests."""

from hypothesis import given, settings
from hypothesis import strategies as st

from lp_ai.parsing.normalize import (
    assign_roles,
    build_blocks,
    build_sections,
    join_text,
    link_footnotes,
    mark_furniture,
    page_labels,
    page_number_offset,
    parse_index_terms,
)
from lp_ai.parsing.types import BBox, Block, OutlineEntry, PageInfo, RawItem

H = 792.0


def pages(n: int, label: bool = False) -> list[PageInfo]:
    return [PageInfo(i, 612, H, str(i + 1) if label else None, 1500) for i in range(n)]


def item(page: int, text: str, y: float = 300, kind: str = "paragraph", **kw: object) -> RawItem:
    return RawItem(kind=kind, text=text, page=page, bbox=BBox(page, 72, y, 540, y + 40), **kw)  # type: ignore[arg-type]


def book(n: int = 8, offset: int = 10) -> list[RawItem]:
    """n pages with a running header, a page number footer and two body paragraphs."""
    items = []
    for p in range(n):
        items.append(
            item(p, f"2.{p % 3} • Strategic Planning     {p + offset}", y=20, kind="paragraph")
        )
        items.append(item(p, f"Body text of page {p}. It ends here.", y=100))
        items.append(item(p, f"Second paragraph on page {p}.", y=400))
        items.append(item(p, f"{p + offset}", y=760))
    return items


class TestFurniture:
    def test_running_headers_and_page_numbers_are_furniture(self) -> None:
        info = {p.index: p for p in pages(8)}
        marked = mark_furniture(book(), info)
        furniture = [i.text for i in marked if i.kind == "furniture"]
        assert len(furniture) == 16  # one header and one page number per page
        assert all(i.kind == "paragraph" for i in marked if i.text.startswith(("Body", "Second")))

    def test_a_short_heading_at_the_top_is_not_furniture_without_repetition(self) -> None:
        info = {p.index: p for p in pages(8)}
        items = [*book(), item(3, "1.4 Evolution of the Marketing Concept", y=30, kind="heading")]
        marked = mark_furniture(items, info)
        heading = next(i for i in marked if i.text.startswith("1.4"))
        assert heading.kind == "heading"

    def test_page_number_offset_and_derived_labels(self) -> None:
        info = {p.index: p for p in pages(8)}
        assert page_number_offset(book(offset=10), info) == 10
        labels = page_labels(pages(8), book(offset=10))
        assert labels[0] == "10" and labels[7] == "17"

    def test_the_pdfs_own_labels_win(self) -> None:
        assert page_labels(pages(4, label=True), book(4, offset=50))[0] == "1"


class TestBlocks:
    def test_hyphenation_is_repaired_only_inside_words(self) -> None:
        assert join_text("the mar-", "keting mix") == "the marketing mix"
        assert join_text("well-", "Known") == "well- Known"
        assert join_text("cost -", "benefit") == "cost - benefit"

    def test_parser_joined_paragraph_keeps_one_box_per_page(self) -> None:
        items = [
            item(0, "A paragraph that con-", y=700),
            item(1, "tinues here.", y=60, joins_previous=True),
        ]
        [block] = build_blocks(items)
        assert block.text == "A paragraph that continues here."
        assert [b.page for b in block.bboxes] == [0, 1]
        assert (block.page_start, block.page_end) == (0, 1)

    def test_unfinished_sentence_continued_in_lowercase_is_joined(self) -> None:
        items = [
            item(0, "Marketing creates value for", y=700),
            item(1, "customers and firms.", y=60),
        ]
        assert len(build_blocks(items)) == 1

    def test_list_item_continued_on_the_next_page_is_joined(self) -> None:
        items = [
            item(0, "• Step 4: decide what the", y=700, kind="list_item"),
            item(1, "product's cost is.", y=60),
        ]
        [block] = build_blocks(items)
        assert block.kind == "list_item" and block.page_end == 1

    def test_finished_sentence_is_not_joined(self) -> None:
        items = [
            item(0, "A complete sentence.", y=700),
            item(1, "another paragraph starts lowercase.", y=60),
        ]
        assert len(build_blocks(items)) == 2

    def test_furniture_never_becomes_a_block(self) -> None:
        info = {p.index: p for p in pages(8)}
        blocks = build_blocks(mark_furniture(book(), info))
        assert len(blocks) == 16
        assert [b.ordinal for b in blocks] == list(range(16))


class TestSections:
    def test_bookmarks_define_sections_and_blocks_follow_positions(self) -> None:
        items = [
            item(0, "Copyright notice.", y=100),
            item(1, "Chapter 1 Marketing", y=80, kind="heading"),
            item(1, "Intro text.", y=200),
            item(2, "1.1 The Marketing Mix", y=300, kind="heading"),
            item(2, "Mix text.", y=400),
            item(3, "Index", y=80, kind="heading"),
            item(3, "positioning, 12, 45–47 pricing, 8", y=200),
        ]
        outline = [
            OutlineEntry("Chapter 1 Marketing", 0, 1, 80),
            OutlineEntry("1.1 The Marketing Mix", 1, 2, 300),
            OutlineEntry("Index", 0, 3, None),
        ]
        blocks = build_blocks(items)
        sections = build_sections(blocks, outline, pages(4))
        assign_roles(sections)
        titles = [s.title for s in sections]
        assert titles == ["Front matter", "Chapter 1 Marketing", "1.1 The Marketing Mix", "Index"]
        assert sections[2].path == ["Chapter 1 Marketing", "1.1 The Marketing Mix"]
        assert sections[2].parent == 1
        assert [sections[b.section].title for b in blocks] == [
            "Front matter", "Chapter 1 Marketing", "Chapter 1 Marketing",
            "1.1 The Marketing Mix", "1.1 The Marketing Mix", "Index", "Index",
        ]  # fmt: skip
        assert [s.role for s in sections] == ["front_matter", "body", "body", "index"]

    def test_without_bookmarks_numbered_headings_set_levels(self) -> None:
        items = [
            item(0, "Chapter 2 Strategy", y=80, kind="heading"),
            item(0, "2.1 Goals", y=200, kind="heading"),
            item(0, "Learning Outcomes", y=300, kind="heading"),
            item(0, "Text.", y=400),
        ]
        sections = build_sections(build_blocks(items), [], pages(1))
        assert [(s.title, s.level) for s in sections] == [
            ("Chapter 2 Strategy", 1), ("2.1 Goals", 2), ("Learning Outcomes", 3)
        ]  # fmt: skip

    def test_without_bookmarks_or_headings_pages_are_grouped(self) -> None:
        items = [item(p, f"Text {p}.") for p in range(25)]
        sections = build_sections(build_blocks(items), [], pages(25))
        assert [s.title for s in sections] == ["Pages 1–10", "Pages 11–20", "Pages 21–25"]


def test_footnotes_link_to_the_paragraph_with_their_marker() -> None:
    blocks = build_blocks(
        [
            item(0, "Gatorade holds 67.7 percent of the market.1 Rivals trail.", y=100),
            item(0, "Another paragraph.", y=300),
            item(0, "1 Source: industry report, 2023.", y=700, kind="footnote"),
        ]
    )
    assert link_footnotes(blocks) == 1
    assert blocks[2].footnote_of == 0


def test_index_terms_are_parsed_with_ranges_and_roman_numerals() -> None:
    terms = parse_index_terms(["positioning, 12, 45–47 pricing, 8 preface, xiv"])
    assert terms == {"positioning": ["12", "45–47"], "pricing": ["8"], "preface": ["xiv"]}


# ----------------------------------------------------------------------------- properties
words = st.text(alphabet=st.sampled_from("abcdefghij "), min_size=1, max_size=30).filter(str.strip)


@st.composite
def books(draw: st.DrawFn) -> tuple[list[RawItem], int]:
    n = draw(st.integers(1, 12))
    items: list[RawItem] = []
    for p in range(n):
        for k in range(draw(st.integers(0, 5))):
            kind = draw(
                st.sampled_from(["paragraph", "heading", "list_item", "furniture", "footnote"])
            )
            items.append(
                item(
                    p,
                    draw(words),
                    y=60 + 120 * k,
                    kind=kind,
                    joins_previous=draw(st.booleans()) and k == 0,
                )
            )
    return items, n


@settings(max_examples=150, deadline=None)
@given(books())
def test_every_body_word_ends_up_in_exactly_one_block(data: tuple[list[RawItem], int]) -> None:
    items, _n = data
    blocks = build_blocks(items)
    expected = [w for i in items if i.kind != "furniture" for w in i.text.split()]
    got = [w for b in blocks for w in b.text.split()]
    # Hyphen repair can merge "x-" + "y"; the generated text has no hyphens, so words match 1:1.
    assert got == expected
    assert [b.ordinal for b in blocks] == list(range(len(blocks)))
    assert all(b.page_start <= b.page_end for b in blocks)


@settings(max_examples=150, deadline=None)
@given(books())
def test_sections_cover_every_block_in_order(data: tuple[list[RawItem], int]) -> None:
    items, n = data
    blocks = build_blocks(items)
    sections = build_sections(blocks, [], pages(n))
    assert [s.ordinal for s in sections] == list(range(len(sections)))
    assert all(0 <= b.section < len(sections) for b in blocks)
    # Blocks are assigned in document order: section ordinals never go backwards.
    assert [b.section for b in blocks] == sorted(b.section for b in blocks)
    for s in sections:
        assert s.page_start <= s.page_end
        if s.parent is not None:
            assert sections[s.parent].level < s.level
            assert s.path[:-1] == sections[s.parent].path


def test_block_kinds_are_the_database_enum() -> None:
    allowed = {
        "paragraph",
        "heading",
        "list_item",
        "table",
        "figure",
        "caption",
        "footnote",
        "quote",
        "code",
        "equation",
        "sidebar",
    }
    kinds = [
        "heading",
        "paragraph",
        "list_item",
        "table",
        "figure",
        "caption",
        "footnote",
        "quote",
        "code",
        "equation",
        "sidebar",
        "index",
    ]
    blocks: list[Block] = build_blocks(
        [item(0, f"text {k}", y=50 + 40 * i, kind=k) for i, k in enumerate(kinds)]
    )
    assert {b.kind for b in blocks} <= allowed
