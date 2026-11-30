"""Retrieval chunks and analysis units (lp_ai.segmenting): examples plus property tests."""

from hypothesis import given, settings
from hypothesis import strategies as st

from lp_ai.segmenting import SegBlock, SegSection, analysis_units, retrieval_chunks

SECTIONS = [
    SegSection(0, 1, "Contents", ("Contents",), "front_matter", None),
    SegSection(1, 1, "Chapter 1", ("Chapter 1",), "body", None),
    SegSection(2, 2, "1.1 Mix", ("Chapter 1", "1.1 Mix"), "body", 1),
    SegSection(3, 1, "Chapter 2", ("Chapter 2",), "body", None),
    SegSection(4, 1, "Index", ("Index",), "index", None),
]


def blocks(spec: list[tuple[int, int]]) -> list[SegBlock]:
    """(section ordinal, tokens) per block."""
    return [SegBlock(1000 + i, i, s, "paragraph", f"block {i}", t) for i, (s, t) in enumerate(spec)]


def test_chunks_skip_front_matter_and_index_and_never_cross_chapters() -> None:
    bs = blocks([(0, 50), (1, 100), (2, 100), (2, 100), (3, 100), (4, 50)])
    chunks = retrieval_chunks(bs, SECTIONS, target_tokens=350)
    ids = [c.block_ids for c in chunks]
    assert ids == [[1001, 1002, 1003], [1004]]


def test_chunks_overlap_by_one_block_when_full() -> None:
    bs = blocks([(1, 150)] * 5)
    chunks = retrieval_chunks(bs, SECTIONS, target_tokens=350)
    assert [c.block_ids for c in chunks] == [[1000, 1001], [1001, 1002], [1002, 1003], [1003, 1004]]


def test_units_split_long_sections_and_merge_small_siblings() -> None:
    sections = [
        SegSection(0, 1, "Ch", ("Ch",), "body", None),
        SegSection(1, 2, "A", ("Ch", "A"), "body", 0),
        SegSection(2, 2, "B", ("Ch", "B"), "body", 0),
        SegSection(3, 2, "C", ("Ch", "C"), "body", 0),
    ]
    bs = blocks([(1, 1500), (1, 1500), (2, 200), (3, 300)])
    units = analysis_units(bs, sections, max_tokens=2500, min_tokens=600)
    assert [u.block_ids for u in units] == [[1000], [1001, 1002, 1003]]
    assert units[1].sections == [1, 2, 3]


@st.composite
def books(draw: st.DrawFn) -> list[SegBlock]:
    spec = []
    for _ in range(draw(st.integers(1, 60))):
        spec.append((draw(st.sampled_from([0, 1, 2, 3, 4])), draw(st.integers(5, 900))))
    spec.sort(key=lambda s: s[0])  # blocks come in document order
    return blocks(spec)


@settings(max_examples=150, deadline=None)
@given(books())
def test_every_body_block_is_in_exactly_one_unit_and_some_chunk(bs: list[SegBlock]) -> None:
    body = [b.id for b in bs if SECTIONS[b.section].role == "body"]
    units = analysis_units(bs, SECTIONS)
    assert [i for u in units for i in u.block_ids] == body
    chunked = {i for c in retrieval_chunks(bs, SECTIONS) for i in c.block_ids}
    assert chunked == set(body)
    for u in units:
        assert u.tokens <= 2500 or len(u.block_ids) == 1
