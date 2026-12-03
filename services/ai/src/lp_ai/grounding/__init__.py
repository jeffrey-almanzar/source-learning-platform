"""Grounding checks shared by every stage that turns model output into cited statements
(CURRICULUM_DESIGN §7.3): extraction now, synthesis, lessons and Q&A later.

Pure and deterministic, except that the support check takes cosine similarities computed by the
caller (embeddings live in `lp_ai.llm.embeddings`), so this module never loads a model.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum

STOPWORDS = frozenset(
    """a an the and or of to in on is are was were be been being it its this that these those
    from at into their they them can will may should would could not no but if so than such which
    who what when where how also more most other some any all each both by for with as about
    over under between through during before after up down out off very just only own same too
    has have had having do does did doing our your his her we you he she i me my us one""".split()  # noqa: SIM905
)

_WORD = re.compile(r"[a-z0-9]+")


def content_words(text: str) -> set[str]:
    """Lowercased words that carry meaning (no stopwords, no 1-2 letter tokens)."""
    return {w for w in _WORD.findall(text.lower()) if w not in STOPWORDS and len(w) > 2}


def _stem(word: str) -> str:
    """A crude suffix strip, enough to match "brands"/"brand", "creates"/"created"/"create"."""
    if word.endswith("ies") and len(word) > 4:
        word = word[:-3] + "y"
    elif word.endswith(("sses", "xes", "ches", "shes")):
        word = word[:-2]
    elif word.endswith("s") and not word.endswith("ss") and len(word) > 3:
        word = word[:-1]
    for suffix in ("ing", "ed"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            word = word[: -len(suffix)]
            break
    return word.removesuffix("e") if len(word) > 3 else word


def overlap(claim: str, evidence: str) -> float:
    """Share of the claim's content words (stemmed) that appear in the evidence."""
    want = {_stem(w) for w in content_words(claim)}
    if not want:
        return 0.0
    have = {_stem(w) for w in content_words(evidence)}
    return len(want & have) / len(want)


# ----------------------------------------------------------------------------- citations
@dataclass(frozen=True, slots=True)
class CitationCheck:
    valid: list[str]
    invalid: list[str]


def check_citations(
    cited: Iterable[str], allowed: Mapping[str, object] | set[str]
) -> CitationCheck:
    """Splits cited ids into those present in the context the model was given and the rest.
    Keeps the model's order and drops repeats."""
    valid: list[str] = []
    invalid: list[str] = []
    for cid in cited:
        cid = cid.strip().strip("[]")
        target = valid if cid in allowed else invalid
        if cid not in target:
            target.append(cid)
    return CitationCheck(valid, invalid)


def redirect_headings(
    cited: Sequence[str], order: Sequence[str], kinds: Mapping[str, str]
) -> list[str]:
    """A citation of a heading alone ("Place utility") points at the paragraph under it instead:
    Spike B found 13 of 100 claims citing only a heading. Non-heading citations are kept as is."""
    if not cited or any(kinds.get(c) != "heading" for c in cited):
        return list(cited)
    position = {bid: i for i, bid in enumerate(order)}
    out: list[str] = []
    for c in cited:
        i = position.get(c)
        nxt = None
        if i is not None:
            nxt = next((b for b in order[i + 1 :] if kinds.get(b) != "heading"), None)
        target = nxt or c
        if target not in out:
            out.append(target)
    return out


# ----------------------------------------------------------------------------- support
class Support(StrEnum):
    SUPPORTED = "supported"  # keep as stated
    WEAK = "weak"  # keep, downgraded to interpretation
    UNRELATED = "unrelated"  # drop


@dataclass(frozen=True, slots=True)
class SupportThresholds:
    """Defaults from Spike B (cosine ≥ 0.6 and word overlap ≥ 0.3 = supported). Below the lower
    pair the claim has nothing to do with its citation and is dropped."""

    cosine: float = 0.6
    overlap: float = 0.3
    drop_cosine: float = 0.35
    drop_overlap: float = 0.1


def judge_support(
    cosine: float, word_overlap: float, t: SupportThresholds = SupportThresholds()
) -> Support:
    if cosine >= t.cosine and word_overlap >= t.overlap:
        return Support.SUPPORTED
    if cosine < t.drop_cosine or word_overlap < t.drop_overlap:
        return Support.UNRELATED
    return Support.WEAK


def support_score(cosine: float, word_overlap: float) -> float:
    """One number for `claims.support` (the mean of the two signals, 0-1)."""
    return round(max(0.0, min(1.0, (cosine + word_overlap) / 2)), 4)
