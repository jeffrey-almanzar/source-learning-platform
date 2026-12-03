"""Extraction, the "map" step (CURRICULUM_DESIGN §4.3): one structured LLM call per analysis
unit turns the book's text into concept mentions and atomic claims, each citing the unit's blocks.

This module is pure (no I/O): what the model sees, the output schema, the semantic validation fed
to repair turns, and the salvage of a model answer into cited claims. The stage
(`lp_ai.pipeline.stages.extract`) adds the database, the LLM client and the support check.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel, Field

from lp_ai.grounding import check_citations, redirect_headings

PROMPT_VERSION = "extract-2"

ConceptKind = Literal["concept", "framework", "technique", "principle", "metric", "term"]
ClaimType = Literal[
    "definition", "principle", "recommendation", "evidence", "example", "warning", "comparison"
]


# ----------------------------------------------------------------------------- output schema
# Every field is required (nullable where "none" is a valid answer): with schema-constrained
# decoding, a field that has a default is optional, and the model leaves it out. In the first
# recorded run Qwen3 8B omitted every claim's `concepts` and every `definition`.
class Definition(BaseModel):
    text: str = Field(description="The book's definition, paraphrased closely")
    block_ids: list[str] = Field(min_length=1, max_length=3)


class ConceptOut(BaseModel):
    name: str = Field(description="The name the book uses")
    aliases: list[str] = Field(max_length=4)
    kind: ConceptKind
    definition: Definition | None = Field(
        description="null unless the passage defines or explains it"
    )
    introduced_here: bool = Field(description="Defined or explained here, not only mentioned")
    depends_on: list[str] = Field(max_length=4, description="Concepts the text treats as known")


class ClaimOut(BaseModel):
    text: str = Field(description="One atomic statement the book makes")
    block_ids: list[str] = Field(min_length=1, max_length=4)
    concepts: list[str] = Field(
        min_length=1, max_length=4, description="Names from `concepts` this claim is about"
    )
    type: ClaimType
    conditions: str | None = Field(description="Limits the book puts on the claim, or null")
    stance: Literal["stated", "interpretation"]


class SectionExtraction(BaseModel):
    # Spike B: 8B hit a cap of 15 concepts in 5 of 9 units, so the caps are higher here.
    concepts: list[ConceptOut] = Field(max_length=20)
    claims: list[ClaimOut] = Field(max_length=25)


SYSTEM = """You extract teachable knowledge from one passage of a book.
Rules:
- Use only what the passage says. Cite the ids of the blocks that support each item, exactly as
  shown (B123). Cite the paragraph that says it, not the heading above it.
- Concepts: ideas, frameworks, techniques, principles, metrics or terms a learner must understand.
  Use the book's own name. If the glossary already has the same idea, reuse that exact name.
  Give a definition only when the passage defines or explains the concept.
- Claims: atomic statements (one idea each), in your own words but faithful to the text.
  List the concepts each claim is about, using the exact names from your concepts list.
  stance = "stated" when the passage says it; "interpretation" when you infer it.
- Fill `conditions` when the book limits a claim ("for B2B firms", "in early-stage companies").
- Skip exercises, questions to the reader, and navigation text.
Return JSON only."""


# ----------------------------------------------------------------------------- input
#: End-of-chapter apparatus: restates the chapter (summaries, key-term lists) or asks the reader
#: questions. Not extracted: it would duplicate claims, and the key-term lists are the reference
#: the evaluation scores concept recall against (EVALUATION §3).
APPARATUS = re.compile(
    r"^(key (terms|concepts)|glossary|chapter (outline|summary|review)|summary|review questions?|"
    r"discussion questions?|case questions?|critical thinking( exercises)?|exercises?|"
    r"suggested (resources|readings?)|further reading|questions for (review|discussion)|"
    r"learning objectives?|(applied .*: )?discussion questions)$",
    re.IGNORECASE,
)
#: OCR'd text this short on a page that has a text layer is text inside an illustration (old
#: adverts in a scan, labels in a diagram): garbled and not the author's prose (PHASE_2 §5).
FIGURE_SNIPPET_WORDS = 8
PROSE_KINDS = frozenset(
    {
        "paragraph",
        "list_item",
        "quote",
        "table",
        "footnote",
        "caption",
        "code",
        "equation",
        "sidebar",
    }
)
MIN_PROSE_WORDS = 15


@dataclass(frozen=True, slots=True)
class UnitBlock:
    id: int
    ordinal: int
    kind: str
    text: str
    ocr: bool
    page_has_text_layer: bool
    section_path: tuple[str, ...]

    @property
    def ref(self) -> str:
        return f"B{self.ordinal}"


@dataclass(slots=True)
class PreparedUnit:
    ordinal: int
    section_path: list[str]
    blocks: list[UnitBlock]
    excluded: dict[str, int] = field(default_factory=dict)
    skip_reason: str | None = None

    @property
    def refs(self) -> dict[str, UnitBlock]:
        return {b.ref: b for b in self.blocks}


def _is_apparatus(path: Iterable[str]) -> bool:
    return any(APPARATUS.match(title.strip().rstrip(":")) for title in path)


def prepare_unit(ordinal: int, section_path: list[str], blocks: list[UnitBlock]) -> PreparedUnit:
    kept: list[UnitBlock] = []
    excluded: dict[str, int] = {}
    for b in blocks:
        reason = None
        if b.kind == "figure":
            reason = "figure"
        elif _is_apparatus(b.section_path):
            reason = "apparatus"
        elif b.ocr and b.page_has_text_layer and len(b.text.split()) < FIGURE_SNIPPET_WORDS:
            reason = "figure_text"
        elif not b.text.strip():
            reason = "empty"
        if reason:
            excluded[reason] = excluded.get(reason, 0) + 1
        else:
            kept.append(b)
    unit = PreparedUnit(ordinal, section_path, kept, excluded)
    prose = sum(len(b.text.split()) for b in kept if b.kind in PROSE_KINDS)
    if not kept:
        unit.skip_reason = "no_blocks"
    elif prose < MIN_PROSE_WORDS:
        unit.skip_reason = "too_little_prose"
    return unit


def glossary_text(names: list[str], budget_chars: int = 600) -> str:
    """The most recent concept names that fit ~150 tokens (CURRICULUM_DESIGN §4.3)."""
    out: list[str] = []
    used = 0
    for name in reversed(names):
        if used + len(name) + 2 > budget_chars:
            break
        out.append(name)
        used += len(name) + 2
    return ", ".join(reversed(out)) or "(none yet)"


def render_prompt(unit: PreparedUnit, glossary: list[str]) -> str:
    lines = [
        f"[{b.ref}] ({b.kind}) {b.text}" if b.kind != "paragraph" else f"[{b.ref}] {b.text}"
        for b in unit.blocks
    ]
    return (
        f"Book section: {' > '.join(unit.section_path)}\n"
        f"Glossary so far: {glossary_text(glossary)}\n\n" + "\n".join(lines)
    )


# ----------------------------------------------------------------------------- validation
def validator(unit: PreparedUnit):  # type: ignore[no-untyped-def]
    """Problems fed back to the model in a repair turn (empty list = valid)."""
    allowed = unit.refs

    def check(value: SectionExtraction) -> list[str]:
        errors: list[str] = []
        for i, c in enumerate(value.claims):
            bad = check_citations(c.block_ids, allowed).invalid
            if bad:
                errors.append(f"claims[{i}] cites {', '.join(bad)}, which are not in this passage")
            if not c.text.strip():
                errors.append(f"claims[{i}] has empty text")
        for i, k in enumerate(value.concepts):
            if k.definition:
                bad = check_citations(k.definition.block_ids, allowed).invalid
                if bad:
                    errors.append(
                        f"concepts[{i}].definition cites {', '.join(bad)}, which are not in this passage"
                    )
            if not k.name.strip():
                errors.append(f"concepts[{i}] has an empty name")
        return errors

    return check


# ----------------------------------------------------------------------------- salvage
@dataclass(slots=True)
class ExtractedClaim:
    ordinal: int
    text: str
    block_ids: list[int]
    concepts: list[str]
    type: str
    conditions: str | None
    stance: str


@dataclass(slots=True)
class Mention:
    """One concept as one unit mentions it; merge_in_book groups these into book concepts."""

    unit: int
    name: str
    aliases: list[str]
    kind: str
    introduced_here: bool
    depends_on: list[str]
    definition_claim: int | None  # ExtractedClaim.ordinal within the unit
    first_block: int | None


@dataclass(slots=True)
class UnitResult:
    unit: int
    claims: list[ExtractedClaim]
    mentions: list[Mention]
    dropped: dict[str, int]
    status: str  # valid | repaired | salvaged | failed | skipped | cached


def _clean(text: str | None) -> str | None:
    if text is None:
        return None
    text = " ".join(text.split())
    return text or None


def salvage(unit: PreparedUnit, value: SectionExtraction, status: str) -> UnitResult:
    """Keeps every claim with at least one valid citation (removing the invalid ones), turns
    cited definitions into definition claims, and records concept mentions."""
    refs = unit.refs
    order = [b.ref for b in unit.blocks]
    kinds = {b.ref: b.kind for b in unit.blocks}
    dropped: dict[str, int] = {}

    def drop(reason: str) -> None:
        dropped[reason] = dropped.get(reason, 0) + 1

    def cite(ids: list[str]) -> list[int]:
        valid = check_citations(ids, refs).valid
        if len(valid) < len(set(ids)):
            drop("invalid_citation")
        return [refs[r].id for r in redirect_headings(valid, order, kinds)]

    claims: list[ExtractedClaim] = []
    seen: set[str] = set()
    for c in value.claims:
        text = _clean(c.text)
        blocks = cite(c.block_ids)
        if not text:
            drop("empty_claim")
            continue
        if not blocks:
            drop("no_valid_citation")
            continue
        key = text.lower()
        if key in seen:
            drop("duplicate_claim")
            continue
        seen.add(key)
        claims.append(
            ExtractedClaim(
                ordinal=len(claims),
                text=text,
                block_ids=blocks,
                concepts=[n for n in (_clean(x) for x in c.concepts) if n],
                type=c.type,
                conditions=_clean(c.conditions),
                stance=c.stance,
            )
        )

    mentions: list[Mention] = []
    for k in value.concepts:
        name = _clean(k.name)
        if not name:
            drop("empty_concept")
            continue
        definition_claim: int | None = None
        if k.definition and _clean(k.definition.text):
            blocks = cite(k.definition.block_ids)
            if blocks:
                existing = next(
                    (
                        cl
                        for cl in claims
                        if cl.type == "definition"
                        and name.lower() in (x.lower() for x in cl.concepts)
                    ),
                    None,
                )
                if existing:
                    definition_claim = existing.ordinal
                else:
                    claim = ExtractedClaim(
                        ordinal=len(claims),
                        text=f"{name}: {_clean(k.definition.text)}",
                        block_ids=blocks,
                        concepts=[name],
                        type="definition",
                        conditions=None,
                        stance="stated",
                    )
                    claims.append(claim)
                    definition_claim = claim.ordinal
            else:
                drop("definition_without_citation")
        first = None
        if definition_claim is not None:
            first = claims[definition_claim].block_ids[0]
        else:
            lname = name.lower()
            first = next(
                (cl.block_ids[0] for cl in claims if lname in (x.lower() for x in cl.concepts)),
                None,
            )
        mentions.append(
            Mention(
                unit=unit.ordinal,
                name=name,
                aliases=[
                    a for a in (_clean(x) for x in k.aliases) if a and a.lower() != name.lower()
                ],
                kind=k.kind,
                introduced_here=k.introduced_here,
                depends_on=[d for d in (_clean(x) for x in k.depends_on) if d],
                definition_claim=definition_claim,
                first_block=first,
            )
        )
    return UnitResult(unit.ordinal, claims, mentions, dropped, status)
