from lp_ai.extraction import (
    ClaimOut,
    ConceptOut,
    SectionExtraction,
    UnitBlock,
    glossary_text,
    prepare_unit,
    render_prompt,
    salvage,
    validator,
)

PATH = ("1 Marketing", "1.1 What is marketing")


def concept(**kw: object) -> ConceptOut:
    return ConceptOut.model_validate({"aliases": [], "definition": None, "depends_on": []} | kw)


def claim(**kw: object) -> ClaimOut:
    return ClaimOut.model_validate({"concepts": ["marketing"], "conditions": None} | kw)


def block(ordinal: int, text: str, kind: str = "paragraph", **kw: object) -> UnitBlock:
    args: dict[str, object] = {
        "ocr": False,
        "page_has_text_layer": True,
        "section_path": PATH,
    } | kw
    return UnitBlock(
        id=1000 + ordinal,
        ordinal=ordinal,
        kind=kind,
        text=text,
        ocr=bool(args["ocr"]),
        page_has_text_layer=bool(args["page_has_text_layer"]),
        section_path=tuple(args["section_path"]),  # type: ignore[arg-type]
    )


PROSE = "Marketing is the process of creating value for customers and building strong relationships with them over time."


def unit_with(*blocks: UnitBlock):  # type: ignore[no-untyped-def]
    return prepare_unit(3, list(PATH), list(blocks))


def test_apparatus_figures_and_ocr_snippets_are_excluded() -> None:
    u = unit_with(
        block(1, "Positioning", "heading"),
        block(2, PROSE),
        block(3, "", "figure"),
        block(4, "SOAP 5c", ocr=True),  # text inside an advert on a text page
        block(5, "brand: a name or symbol", section_path=(*PATH, "Key Terms")),
        block(6, "What is a brand?", section_path=("1 Marketing", "Review Questions")),
    )
    assert [b.ordinal for b in u.blocks] == [1, 2]
    assert u.excluded == {"figure": 1, "figure_text": 1, "apparatus": 2}
    assert u.skip_reason is None


def test_short_ocr_text_on_a_scanned_page_is_kept() -> None:
    u = unit_with(
        block(1, "CHAPTER IV", "heading", ocr=True, page_has_text_layer=False),
        block(2, PROSE, ocr=True, page_has_text_layer=False),
    )
    assert len(u.blocks) == 2


def test_units_without_prose_are_skipped() -> None:
    assert unit_with(block(1, "Contents", "heading")).skip_reason == "too_little_prose"
    assert unit_with(block(1, "", "figure")).skip_reason == "no_blocks"


def test_all_table_unit_is_still_extracted() -> None:
    table = "| Utility | Meaning |\n| form | the product's design |\n| place | where it is available to buy and use |\n| time | when it is available to the customer |"
    u = unit_with(block(1, table, "table"))
    assert u.skip_reason is None
    assert "[B1] (table)" in render_prompt(u, [])


def test_prompt_shows_ids_path_and_glossary() -> None:
    u = unit_with(block(7, PROSE))
    p = render_prompt(u, ["value", "customer"])
    assert "1 Marketing > 1.1 What is marketing" in p
    assert "Glossary so far: value, customer" in p
    assert f"[B7] {PROSE}" in p


def test_glossary_keeps_the_most_recent_names_within_budget() -> None:
    names = [f"concept number {i}" for i in range(100)]
    text = glossary_text(names, budget_chars=60)
    assert text.endswith("concept number 99")
    assert "concept number 0," not in text
    assert len(text) <= 60


def test_validator_reports_citations_outside_the_unit() -> None:
    u = unit_with(block(1, PROSE))
    out = SectionExtraction(
        concepts=[
            concept(
                name="marketing",
                kind="concept",
                introduced_here=True,
                definition={"text": "creating value", "block_ids": ["B9"]},
            )
        ],
        claims=[claim(text="x", block_ids=["B1", "B2"], type="principle", stance="stated")],
    )
    errors = validator(u)(out)
    assert any("claims[0] cites B2" in e for e in errors)
    assert any("concepts[0].definition cites B9" in e for e in errors)


def test_salvage_keeps_valid_citations_drops_uncited_and_adds_definition_claims() -> None:
    u = unit_with(block(1, "Marketing", "heading"), block(2, PROSE), block(3, PROSE))
    out = SectionExtraction(
        concepts=[
            concept(
                name="Marketing",
                aliases=["marketing", "the marketing process"],
                kind="concept",
                introduced_here=True,
                definition={"text": "creating value for customers", "block_ids": ["B2"]},
                depends_on=["customer"],
            ),
            concept(name="value", kind="term", introduced_here=False),
        ],
        claims=[
            claim(
                text="Marketing builds relationships.",
                block_ids=["B3", "B42"],
                concepts=["marketing"],
                type="principle",
                stance="stated",
            ),
            claim(text="Invented claim.", block_ids=["B42"], type="principle", stance="stated"),
            claim(
                text="Heading only.",
                block_ids=["B1"],
                concepts=["value"],
                type="principle",
                stance="stated",
            ),
            claim(
                text="marketing builds relationships.",
                block_ids=["B3"],
                type="principle",
                stance="stated",
            ),
        ],
    )
    r = salvage(u, out, "valid")
    assert [c.text for c in r.claims] == [
        "Marketing builds relationships.",
        "Heading only.",
        "Marketing: creating value for customers",
    ]
    assert r.claims[0].block_ids == [1003]  # B42 removed
    assert r.claims[1].block_ids == [1002]  # heading redirected to the paragraph below
    assert r.claims[2].type == "definition" and r.claims[2].block_ids == [1002]
    assert r.dropped == {"invalid_citation": 2, "no_valid_citation": 1, "duplicate_claim": 1}
    marketing, value = r.mentions
    assert marketing.aliases == ["the marketing process"]
    assert marketing.definition_claim == 2 and marketing.first_block == 1002
    assert value.definition_claim is None and value.first_block == 1002
