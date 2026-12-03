from hypothesis import given
from hypothesis import strategies as st

from lp_ai.merging import (
    MentionIn,
    attach_claims,
    build_concepts,
    depends_on_edges,
    group_by_name,
    heading_key,
    merge_concepts,
    name_keys,
    normalize_name,
    score_salience,
)


def mention(unit: int, name: str, *aliases: str, **kw: object) -> MentionIn:
    return MentionIn(
        unit=unit,
        name=name,
        aliases=aliases,
        kind=str(kw.get("kind", "concept")),
        introduced_here=bool(kw.get("introduced", False)),
        depends_on=tuple(kw.get("depends_on", ())),  # type: ignore[arg-type]
        definition_claim=kw.get("definition_claim"),  # type: ignore[arg-type]
        first_block=kw.get("first_block"),  # type: ignore[arg-type]
    )


def test_normalize_name() -> None:
    assert normalize_name("The Marketing Strategies") == "marketing strategy"
    assert (
        normalize_name("Customer Relationship Management (CRM)")
        == "customer relationship management"
    )
    assert normalize_name("goods and services") == "goods and service"
    assert normalize_name("Business") == "business"
    assert normalize_name("Analysis") == "analysis"
    assert normalize_name("Marketer’s mindset") == "marketer mindset"
    assert normalize_name("R&D") == "r and d"
    assert name_keys("Customer Relationship Management (CRM)") == {
        "customer relationship management",
        "crm",
    }
    assert heading_key("1.3 Positioning") == "positioning"


def test_mentions_merge_by_name_alias_and_acronym() -> None:
    ms = [
        mention(
            0,
            "Customer relationship management (CRM)",
            introduced=True,
            definition_claim=0,
            first_block=10,
        ),
        mention(4, "CRM", first_block=50),
        mention(5, "customer relationship managements", first_block=60),
        mention(1, "Positioning"),
        mention(2, "brand positioning", "positioning"),
        mention(3, "Market segmentation"),
    ]
    concepts = build_concepts(ms, group_by_name(ms))
    names = sorted(c.name for c in concepts)
    assert names == ["Customer relationship management (CRM)", "Market segmentation", "Positioning"]
    crm = next(c for c in concepts if c.name.startswith("Customer"))
    assert crm.units == {0, 4, 5}
    assert crm.first_block == 10
    assert crm.definition_claims == [(0, 0)]
    assert "CRM" in crm.aliases


def test_claims_attach_by_any_name_and_salience_ranks_the_defined_and_indexed() -> None:
    ms = [
        mention(0, "Positioning", introduced=True, definition_claim=0),
        mention(1, "Positioning"),
        mention(1, "word of mouth"),
        mention(2, "Perceptual map", depends_on=("positioning",)),
    ]
    concepts = build_concepts(ms, group_by_name(ms))
    attach_claims(
        concepts,
        [
            (0, 0, ["positioning"]),
            (1, 0, ["Positionings"]),
            (1, 1, ["word of mouth"]),
            (2, 0, ["perceptual maps"]),
        ],
    )
    score_salience(
        concepts,
        index_keys={"positioning"},
        heading_keys={"perceptual map"},
        chapter_of_unit={0: "ch1", 1: "ch2", 2: "ch2"},
    )
    by = {c.name: c for c in concepts}
    assert by["Positioning"].claims == {(0, 0), (1, 0)}
    assert by["Positioning"].in_graph and by["Perceptual map"].in_graph
    assert not by["word of mouth"].in_graph  # one claim, no definition, index or heading
    assert by["Positioning"].salience > by["Perceptual map"].salience > by["word of mouth"].salience
    edges = depends_on_edges(concepts, ms)
    assert edges == {(concepts.index(by["Positioning"]), concepts.index(by["Perceptual map"])): 1}


def test_graph_cap() -> None:
    ms = [mention(i, f"concept {i}", definition_claim=0) for i in range(10)]
    concepts = build_concepts(ms, group_by_name(ms))
    attach_claims(concepts, [])
    score_salience(concepts, index_keys=set(), heading_keys=set(), chapter_of_unit={}, cap=4)
    assert sum(c.in_graph for c in concepts) == 4


def test_gray_zone_merge_combines_and_remaps() -> None:
    ms = [
        mention(0, "unique selling proposition", first_block=30),
        mention(1, "value proposition", first_block=20),
        mention(2, "brand"),
    ]
    concepts = build_concepts(ms, group_by_name(ms))
    merged, new_index = merge_concepts(concepts, [(0, 1)])
    assert len(merged) == 2
    assert new_index[0] == new_index[1] != new_index[2]
    head = merged[new_index[0]]
    assert head.first_block == 20 and "value proposition" in head.aliases


@given(
    st.lists(
        st.sampled_from(
            ["brand", "Brands", "the brand", "brand equity", "equity", "Brand (B)", "B"]
        ),
        min_size=1,
        max_size=12,
    )
)
def test_every_mention_lands_in_exactly_one_concept(names: list[str]) -> None:
    ms = [mention(i, n) for i, n in enumerate(names)]
    concepts = build_concepts(ms, group_by_name(ms))
    members = sorted(m for c in concepts for m in c.members)
    assert members == list(range(len(ms)))
    # Mentions sharing a normalised name always share a concept.
    owner = {m: i for i, c in enumerate(concepts) for m in c.members}
    for i, a in enumerate(ms):
        for j, b in enumerate(ms):
            if normalize_name(a.name) == normalize_name(b.name):
                assert owner[i] == owner[j]
