from lp_ai.grounding import (
    Support,
    check_citations,
    judge_support,
    overlap,
    redirect_headings,
    support_score,
)


def test_check_citations_keeps_order_strips_brackets_and_dedupes() -> None:
    res = check_citations(["B3", "[B1]", "B3", "B99"], {"B1", "B3"})
    assert res.valid == ["B3", "B1"]
    assert res.invalid == ["B99"]


def test_heading_only_citation_moves_to_the_paragraph_below() -> None:
    order = ["B1", "B2", "B3", "B4"]
    kinds = {"B1": "heading", "B2": "heading", "B3": "paragraph", "B4": "paragraph"}
    assert redirect_headings(["B1"], order, kinds) == ["B3"]
    # A heading cited with a paragraph is left alone.
    assert redirect_headings(["B2", "B4"], order, kinds) == ["B2", "B4"]
    # A heading at the end of the unit has nothing below it: kept.
    assert redirect_headings(["B9"], order, {"B9": "heading"}) == ["B9"]


def test_overlap_ignores_stopwords_and_plurals() -> None:
    assert overlap("Brands create value", "a brand creates the value") == 1.0
    assert overlap("the of and", "anything") == 0.0


def test_support_verdicts() -> None:
    assert judge_support(0.7, 0.5) is Support.SUPPORTED
    assert judge_support(0.5, 0.5) is Support.WEAK
    assert judge_support(0.7, 0.2) is Support.WEAK
    assert judge_support(0.2, 0.9) is Support.UNRELATED
    assert judge_support(0.9, 0.05) is Support.UNRELATED
    assert 0 <= support_score(0.9, 0.4) <= 1
