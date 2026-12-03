"""Merge within a book (CURRICULUM_DESIGN §4.4): concept mentions from every analysis unit become
book concepts. Pure functions; the stage adds embeddings and the gray-zone LLM calls.

1. Normalise names (case, punctuation, plurals, leading articles, "full name (ACRONYM)").
2. Group mentions sharing a normalised name or alias (union-find).
3. Gray-zone pairs (similar meaning, no lexical match) are adjudicated by the stage, which then
   calls `UnionFind.union` for "same" and records "narrower" as a part_of edge.
4. Salience from evidence the book gives: claims, a definition, the back-of-book index,
   headings, and spread across chapters. Only salient concepts enter the graph.
5. In-book relations from `depends_on` (the text treats one concept as already known).
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field

_PAREN = re.compile(r"\(([^)]*)\)")
_NON_WORD = re.compile(r"[^a-z0-9]+")
_ARTICLE = re.compile(r"^(the|a|an) ")
_NUMBERING = re.compile(r"^\s*(chapter\s+)?[\dIVXivx]+(\.\d+)*[.:)]?\s+")
_INVARIANT = ("ss", "us", "is", "ics", "sis")


def _singular(word: str) -> str:
    if len(word) <= 3 or word.endswith(_INVARIANT):
        return word
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    if word.endswith(("ches", "shes", "xes", "sses")):
        return word[:-2]
    if word.endswith("s"):
        return word[:-1]
    return word


def normalize_name(name: str) -> str:
    """ "The 4 Ps of Marketing" -> "4 p of marketing"; "Customer Relationship Management (CRM)"
    -> "customer relationship management". Only the last word is singularised: "marketing
    strategies" and "marketing strategy" match, "goods and services" stays itself."""
    text = _PAREN.sub(" ", name.lower().replace("&", " and ").replace("\u2019", "'"))
    text = text.replace("'s ", " ").replace("'", "")
    text = _NON_WORD.sub(" ", text).strip()
    text = _ARTICLE.sub("", text)
    words = text.split()
    if not words:
        return ""
    words[-1] = _singular(words[-1])
    return " ".join(words)


def name_keys(name: str, aliases: Iterable[str] = ()) -> set[str]:
    """Every normalised form a mention can be matched by, including an acronym in brackets."""
    keys = {normalize_name(name)}
    for inner in _PAREN.findall(name):
        if 2 <= len(inner.strip()) <= 12:
            keys.add(normalize_name(inner))
    for alias in aliases:
        if len(alias.strip()) >= 2:
            keys |= {normalize_name(alias)}
    keys.discard("")
    return keys


def heading_key(title: str) -> str:
    return normalize_name(_NUMBERING.sub("", title))


# ----------------------------------------------------------------------------- union-find
class UnionFind:
    def __init__(self, n: int) -> None:
        self.parent = list(range(n))

    def find(self, i: int) -> int:
        while self.parent[i] != i:
            self.parent[i] = self.parent[self.parent[i]]
            i = self.parent[i]
        return i

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            # The smaller index wins: groups are named after their earliest mention.
            self.parent[max(ra, rb)] = min(ra, rb)

    def groups(self) -> dict[int, list[int]]:
        out: dict[int, list[int]] = {}
        for i in range(len(self.parent)):
            out.setdefault(self.find(i), []).append(i)
        return out


@dataclass(frozen=True, slots=True)
class MentionIn:
    unit: int
    name: str
    aliases: tuple[str, ...]
    kind: str
    introduced_here: bool
    depends_on: tuple[str, ...]
    definition_claim: int | None
    first_block: int | None


def group_by_name(mentions: list[MentionIn]) -> UnionFind:
    uf = UnionFind(len(mentions))
    owner: dict[str, int] = {}
    for i, m in enumerate(mentions):
        for key in name_keys(m.name, m.aliases):
            if key in owner:
                uf.union(owner[key], i)
            else:
                owner[key] = i
    return uf


# ----------------------------------------------------------------------------- book concepts
@dataclass(slots=True)
class BookConcept:
    members: list[int]  # mention indexes
    name: str
    normalized: str
    aliases: list[str]
    kind: str
    keys: set[str]
    definition_claims: list[tuple[int, int]]  # (unit, claim ordinal)
    claims: set[tuple[int, int]] = field(default_factory=set)
    first_block: int | None = None
    units: set[int] = field(default_factory=set)
    introduced: bool = False
    salience: float = 0.0
    in_graph: bool = False

    @property
    def defined(self) -> bool:
        return bool(self.definition_claims)


def build_concepts(mentions: list[MentionIn], uf: UnionFind) -> list[BookConcept]:
    concepts: list[BookConcept] = []
    for _root, members in sorted(uf.groups().items()):
        ms = [mentions[i] for i in members]
        counts = Counter(m.name for m in ms)
        # Most frequent surface form; among ties, one the book introduces, then the earliest.
        best = ms[
            max(range(len(ms)), key=lambda k: (counts[ms[k].name], ms[k].introduced_here, -k))
        ]
        aliases: list[str] = []
        for m in ms:
            for a in (m.name, *m.aliases):
                if a.lower() != best.name.lower() and a.lower() not in (x.lower() for x in aliases):
                    aliases.append(a)
        kinds = Counter(m.kind for m in ms)
        firsts = [m.first_block for m in ms if m.first_block is not None]
        keys: set[str] = set()
        for m in ms:
            keys |= name_keys(m.name, m.aliases)
        concepts.append(
            BookConcept(
                members=members,
                name=best.name,
                normalized=normalize_name(best.name),
                aliases=aliases[:8],
                kind=kinds.most_common(1)[0][0],
                keys=keys,
                definition_claims=[
                    (m.unit, m.definition_claim) for m in ms if m.definition_claim is not None
                ],
                first_block=min(firsts) if firsts else None,
                units={m.unit for m in ms},
                introduced=any(m.introduced_here for m in ms),
            )
        )
    return concepts


def key_index(concepts: list[BookConcept]) -> dict[str, int]:
    """Normalised name -> concept. A key claimed by two concepts goes to the more mentioned."""
    index: dict[str, int] = {}
    for i, c in enumerate(concepts):
        for k in c.keys:
            j = index.get(k)
            if j is None or len(concepts[j].members) < len(c.members):
                index[k] = i
    return index


def attach_claims(concepts: list[BookConcept], claims: list[tuple[int, int, list[str]]]) -> None:
    """Links each claim to every concept it names (by any normalised form)."""
    index = key_index(concepts)
    for unit, ordinal, names in claims:
        for name in names:
            i = index.get(normalize_name(name))
            if i is not None:
                concepts[i].claims.add((unit, ordinal))
    for c in concepts:
        c.claims |= set(c.definition_claims)


def merge_concepts(
    concepts: list[BookConcept], pairs: list[tuple[int, int]]
) -> tuple[list[BookConcept], list[int]]:
    """Applies gray-zone "same concept" verdicts: merges each pair into its earlier concept.
    Returns the merged list and, for every old index, its new index."""
    uf = UnionFind(len(concepts))
    for a, b in pairs:
        uf.union(a, b)
    merged: list[BookConcept] = []
    new_index = [0] * len(concepts)
    for _root, idx in sorted(uf.groups().items()):
        for j in idx:
            new_index[j] = len(merged)
        head = concepts[idx[0]]
        for j in idx[1:]:
            other = concepts[j]
            head.members += other.members
            for alias in (other.name, *other.aliases):
                if alias.lower() != head.name.lower() and alias.lower() not in (
                    x.lower() for x in head.aliases
                ):
                    head.aliases.append(alias)
            head.aliases = head.aliases[:8]
            head.keys |= other.keys
            head.definition_claims += other.definition_claims
            head.claims |= other.claims
            head.units |= other.units
            head.introduced |= other.introduced
            if other.first_block is not None and (
                head.first_block is None or other.first_block < head.first_block
            ):
                head.first_block = other.first_block
        merged.append(head)
    return merged, new_index


# ----------------------------------------------------------------------------- salience
#: Concepts per book that enter the graph (CURRICULUM_DESIGN §4.4: ~100-250 per book).
GRAPH_CAP = 250


def score_salience(
    concepts: list[BookConcept],
    *,
    index_keys: set[str],
    heading_keys: set[str],
    chapter_of_unit: dict[int, str],
    cap: int = GRAPH_CAP,
) -> None:
    for c in concepts:
        chapters = {chapter_of_unit.get(u, "") for u in c.units}
        in_index = bool(c.keys & index_keys)
        in_heading = bool(c.keys & heading_keys)
        c.salience = round(
            math.log1p(len(c.claims))
            + 1.5 * c.defined
            + 0.5 * c.introduced
            + 1.0 * in_index
            + 0.75 * in_heading
            + 0.5 * math.log1p(max(0, len(chapters) - 1)),
            4,
        )
        # Mentioned once and never defined, indexed or a heading: kept for retrieval only.
        c.in_graph = bool(c.claims) and (c.defined or in_index or in_heading or len(c.claims) >= 3)
    ranked = sorted((c for c in concepts if c.in_graph), key=lambda c: -c.salience)
    for c in ranked[cap:]:
        c.in_graph = False


# ----------------------------------------------------------------------------- relations
def depends_on_edges(
    concepts: list[BookConcept], mentions: list[MentionIn]
) -> dict[tuple[int, int], int]:
    """(prerequisite, dependent) -> number of mentions that say so."""
    index = key_index(concepts)
    owner = {m: ci for ci, c in enumerate(concepts) for m in c.members}
    edges: Counter[tuple[int, int]] = Counter()
    for mi, m in enumerate(mentions):
        dependent = owner[mi]
        for name in m.depends_on:
            pre = index.get(normalize_name(name))
            if pre is not None and pre != dependent:
                edges[(pre, dependent)] += 1
    return dict(edges)


def concept_text(c: BookConcept, definitions: dict[tuple[int, int], str]) -> str:
    """What gets embedded for gray-zone matching: the name plus the book's definition."""
    for key in c.definition_claims:
        if key in definitions:
            return definitions[key]
    return c.name
