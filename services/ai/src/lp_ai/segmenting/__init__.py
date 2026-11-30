"""Analysis units and retrieval chunks (CURRICULUM_DESIGN §4.2): pure, deterministic, and
built from whole blocks so every unit and chunk maps back to citable blocks."""

from __future__ import annotations

from dataclasses import dataclass, field

#: Section roles whose text is never taught or retrieved (tables of contents, indexes, references).
EXCLUDED_ROLES = frozenset({"front_matter", "index", "bibliography"})


@dataclass(frozen=True, slots=True)
class SegBlock:
    id: int
    ordinal: int
    section: int  # section ordinal
    kind: str
    text: str
    tokens: int


@dataclass(frozen=True, slots=True)
class SegSection:
    ordinal: int
    level: int
    title: str
    path: tuple[str, ...]
    role: str
    parent: int | None


@dataclass(slots=True)
class Chunk:
    ordinal: int
    section: int
    block_ids: list[int]
    text: str
    tokens: int


@dataclass(slots=True)
class Unit:
    ordinal: int
    section_path: list[str]
    sections: list[int]
    block_ids: list[int]
    tokens: int = 0
    notes: list[str] = field(default_factory=list)


def _top_level(sections: dict[int, SegSection], ordinal: int) -> int:
    s = sections[ordinal]
    while s.parent is not None:
        s = sections[s.parent]
    return s.ordinal


def retrieval_chunks(
    blocks: list[SegBlock],
    sections: list[SegSection],
    target_tokens: int = 350,
    overlap_blocks: int = 1,
) -> list[Chunk]:
    """~350-token chunks of whole blocks, with a one-block overlap, never crossing a top-level
    section (chapter). A block larger than the target is a chunk on its own."""
    by_ord = {s.ordinal: s for s in sections}
    usable = [
        b for b in blocks if by_ord[b.section].role not in EXCLUDED_ROLES and b.kind != "figure"
    ]
    chunks: list[Chunk] = []
    current: list[SegBlock] = []

    def emit() -> None:
        if current:
            chunks.append(
                Chunk(
                    ordinal=len(chunks),
                    section=current[0].section,
                    block_ids=[b.id for b in current],
                    text="\n\n".join(b.text for b in current),
                    tokens=sum(b.tokens for b in current),
                )
            )

    for block in usable:
        boundary = current and _top_level(by_ord, current[-1].section) != _top_level(
            by_ord, block.section
        )
        if boundary:
            emit()
            current = []
        elif current and sum(b.tokens for b in current) + block.tokens > target_tokens:
            emit()
            tail = current[-overlap_blocks:] if overlap_blocks else []
            # Overlap only when the tail is small enough to leave room for new text.
            current = [b for b in tail if b.tokens < target_tokens // 2]
        current.append(block)
    emit()
    return chunks


def analysis_units(
    blocks: list[SegBlock],
    sections: list[SegSection],
    max_tokens: int = 2500,
    min_tokens: int = 600,
) -> list[Unit]:
    """Units for extraction: a section's blocks, split at block boundaries above `max_tokens`;
    consecutive small sections under the same parent are merged up to the limit."""
    by_ord = {s.ordinal: s for s in sections}
    groups: dict[int, list[SegBlock]] = {}
    for b in blocks:
        if by_ord[b.section].role in EXCLUDED_ROLES or b.kind == "figure":
            continue
        groups.setdefault(b.section, []).append(b)

    units: list[Unit] = []
    for ordinal in sorted(groups):
        section = by_ord[ordinal]
        chunk: list[SegBlock] = []
        for b in groups[ordinal]:
            if chunk and sum(x.tokens for x in chunk) + b.tokens > max_tokens:
                units.append(_unit(len(units), section, chunk))
                chunk = []
            chunk.append(b)
        if chunk:
            prev = units[-1] if units else None
            small = sum(x.tokens for x in chunk) < min_tokens
            same_parent = prev is not None and by_ord[prev.sections[-1]].parent == section.parent
            if (
                prev
                and small
                and same_parent
                and prev.tokens + sum(x.tokens for x in chunk) <= max_tokens
            ):
                prev.block_ids.extend(x.id for x in chunk)
                prev.tokens += sum(x.tokens for x in chunk)
                prev.sections.append(ordinal)
                prev.notes.append(f"merged small section: {section.title}")
            else:
                units.append(_unit(len(units), section, chunk))
    return units


def _unit(ordinal: int, section: SegSection, blocks: list[SegBlock]) -> Unit:
    return Unit(
        ordinal=ordinal,
        section_path=list(section.path),
        sections=[section.ordinal],
        block_ids=[b.id for b in blocks],
        tokens=sum(b.tokens for b in blocks),
    )
