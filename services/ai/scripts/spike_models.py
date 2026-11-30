"""Phase 1 Spike B: local models on this project's two hardest high-volume tasks (ADR-008).

1. Section extraction (CURRICULUM_DESIGN §4.3) on chapter 1 of OpenStax *Principles of Marketing*
   (9 analysis units), with Qwen3 4B and Qwen3 8B. Measures schema validity, repairs, raw
   citation validity, claim support (embeddings + word overlap), concept recall against the
   chapter's human-written Key Terms, speed and memory.
2. Lesson writing (CURRICULUM_DESIGN §6) from 3 evidence packs built by retrieval over the
   chapter, with both models. Measures schema validity, citation validity, the share of
   "stated" paragraphs that cite evidence, support, speed.

The schemas here are spike prototypes; Phase 3 and Phase 5 turn them into the real ones.
Responses are cached in .data/spike-llm-cache, so a rerun only re-scores.

Usage: uv run python scripts/spike_models.py OUT.json   (needs Ollama with qwen3:4b, qwen3:8b,
qwen3-embedding:0.6b)
"""

from __future__ import annotations

import asyncio
import json
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Literal

import httpx
import numpy as np
from pydantic import BaseModel, Field

from lp_ai.llm.backend import OllamaBackend
from lp_ai.llm.cache import DirCache
from lp_ai.llm.client import LLM, LLMOutputError, LLMRequest
from lp_ai.llm.embeddings import Embedder

REPO = Path(__file__).resolve().parents[3]
FIXTURES = REPO / "evals/golden/extraction"
OLLAMA = "http://localhost:11434"
MODELS = ["qwen3:4b", "qwen3:8b"]
EMBED = "qwen3-embedding:0.6b"
PROMPT_VERSION = "spike-b-1"
SUPPORT_COSINE = 0.6
STOPWORDS = set(
    [
        "a",
        "an",
        "the",
        "and",
        "or",
        "of",
        "to",
        "in",
        "on",
        "for",
        "with",
        "by",
        "as",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "it",
        "its",
        "this",
        "that",
        "these",
        "those",
        "from",
        "at",
        "into",
        "their",
        "they",
        "them",
        "can",
        "will",
        "may",
        "should",
        "would",
        "could",
        "not",
        "no",
        "but",
        "if",
        "so",
        "than",
        "such",
        "which",
        "who",
        "what",
        "when",
        "where",
        "how",
        "also",
        "more",
        "most",
        "other",
        "some",
        "any",
        "all",
        "each",
        "both",
    ]
)


# ----------------------------------------------------------------------------- schemas
class Concept(BaseModel):
    name: str = Field(description="Canonical name as the book uses it")
    aliases: list[str] = Field(default_factory=list, max_length=4)
    kind: Literal["concept", "framework", "technique", "principle", "metric", "term"]
    definition: str | None = Field(None, description="The book's definition, paraphrased closely")
    definition_block_ids: list[str] = Field(default_factory=list, max_length=4)
    introduced_here: bool = Field(description="Defined or explained here, not only mentioned")
    depends_on: list[str] = Field(default_factory=list, max_length=4)


class Claim(BaseModel):
    text: str = Field(description="One atomic statement the book makes")
    block_ids: list[str] = Field(min_length=1, max_length=4)
    concepts: list[str] = Field(default_factory=list, max_length=4)
    type: Literal[
        "definition", "principle", "recommendation", "evidence", "example", "warning", "comparison"
    ]
    conditions: str | None = None
    stance: Literal["stated", "interpretation"]


class SectionExtraction(BaseModel):
    concepts: list[Concept] = Field(max_length=15)
    claims: list[Claim] = Field(max_length=20)


class LessonPart(BaseModel):
    text: str
    grounding: Literal["stated", "interpretation"]
    evidence: list[str] = Field(default_factory=list, max_length=4, description="E ids, e.g. E3")


class CheckQuestion(BaseModel):
    question: str
    answer: str
    evidence: list[str] = Field(min_length=1, max_length=2)


class Lesson(BaseModel):
    title: str
    why_it_matters: str
    explanation: list[LessonPart] = Field(min_length=2, max_length=6)
    example: LessonPart
    common_mistakes: list[LessonPart] = Field(default_factory=list, max_length=3)
    check_questions: list[CheckQuestion] = Field(min_length=2, max_length=3)


# ----------------------------------------------------------------------------- prompts
EXTRACT_SYSTEM = """You extract teachable knowledge from one section of a book.
Rules:
- Only use what the text says. Cite the block ids ([B12]) that support each item.
- Concepts: ideas, frameworks, techniques, principles, metrics or terms a learner must understand.
  Use the book's own name for each; reuse names from the glossary when it is the same idea.
- Claims: atomic statements (one idea each), in your own words but faithful to the text.
  stance = "stated" when the text says it; "interpretation" when you infer it.
- Fill `conditions` when the book limits a claim ("for B2B firms", "in early-stage companies").
Return JSON only."""

LESSON_SYSTEM = """You write one short lesson for a learner, using ONLY the numbered evidence.
- Plain language, short paragraphs.
- Every part with grounding "stated" must cite the evidence ids it relies on (E1, E2…).
- Anything not in the evidence (analogies, applying the idea to the learner's goal) has grounding
  "interpretation" and no evidence.
- `why_it_matters` links the concept to the learner's goal.
Return JSON only."""

LEARNER_GOAL = (
    "I'm a software engineer starting a SaaS. I want practical marketing for an early-stage "
    "product, not theory for big brands."
)
LESSON_CONCEPTS = ["marketing mix", "value proposition", "customer relationship management (CRM)"]


# ----------------------------------------------------------------------------- helpers
def content_words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in STOPWORDS and len(w) > 2}


def overlap(claim: str, evidence: str) -> float:
    c = content_words(claim)
    return len(c & content_words(evidence)) / max(1, len(c))


def norm_term(text: str) -> str:
    text = re.sub(r"\(.*?\)", "", text.lower())
    return " ".join(re.findall(r"[a-z0-9]+", text)).removesuffix("s")


def memory_snapshot() -> dict[str, Any]:
    ps = httpx.get(f"{OLLAMA}/api/ps", timeout=10).json().get("models", [])
    swap = subprocess.run(["sysctl", "-n", "vm.swapusage"], capture_output=True, text=True).stdout
    pressure = subprocess.run(["memory_pressure", "-Q"], capture_output=True, text=True).stdout
    free = re.search(r"free percentage: (\d+)%", pressure)
    return {
        "ollama": [{"model": m["name"], "size_gb": round(m["size"] / 1e9, 2)} for m in ps],
        "swap_used": re.search(r"used = (\S+)", swap).group(1) if "used" in swap else None,  # type: ignore[union-attr]
        "system_free_pct": int(free.group(1)) if free else None,
    }


# ----------------------------------------------------------------------------- task 1
async def extract(llm: LLM, model: str, units: list[dict[str, Any]]) -> dict[str, Any]:
    glossary: list[str] = []
    results = []
    for unit in units:
        ids = {b["id"] for b in unit["blocks"]}
        text = "\n".join(f"[{b['id']}] {b['text']}" for b in unit["blocks"])
        prompt = (
            f"Section: {' > '.join(unit['section_path'])}\n"
            f"Glossary so far: {', '.join(glossary[-40:]) or '(none)'}\n\n{text}"
        )
        req = LLMRequest(
            operation="spike_extract",
            model=model,
            system=EXTRACT_SYSTEM,
            prompt=prompt,
            schema=SectionExtraction,
            prompt_version=PROMPT_VERSION,
            num_ctx=8192,
            max_output_tokens=3072,
        )
        started = time.monotonic()
        before = (llm.stats.input_tokens, llm.stats.output_tokens)
        try:
            res = await llm.structured(req)
            value: SectionExtraction | None = res.value
            status, repairs, hit = "valid", res.repair_attempts, res.cache_hit
        except LLMOutputError as exc:
            value = exc.last_value  # type: ignore[assignment]
            status, repairs, hit = "failed", llm.max_repairs, False
        seconds = time.monotonic() - started
        tin, tout = llm.stats.input_tokens - before[0], llm.stats.output_tokens - before[1]
        cited = valid = 0
        claims = []
        if value:
            for claim in value.claims:
                cited += len(claim.block_ids)
                good = [b for b in claim.block_ids if b in ids]
                valid += len(good)
                if good:
                    claims.append(
                        {
                            "text": claim.text,
                            "blocks": good,
                            "stance": claim.stance,
                            "conditions": claim.conditions,
                        }
                    )
            for concept in value.concepts:
                if concept.name not in glossary:
                    glossary.append(concept.name)
        results.append(
            {
                "unit": unit["unit_id"],
                "status": status,
                "repairs": repairs,
                "cache_hit": hit,
                "seconds": round(seconds, 1),
                "input_tokens": tin,
                "output_tokens": tout,
                "concepts": [c.model_dump() for c in value.concepts] if value else [],
                "claims": claims,
                "citations": cited,
                "valid_citations": valid,
            }
        )
        print(
            f"  {model} {unit['unit_id']} {status} repairs={repairs} {seconds:5.1f}s "
            f"out={tout} concepts={len(value.concepts) if value else 0} claims={len(claims)}",
            flush=True,
        )
    return {"units": results, "memory": memory_snapshot()}


async def score_extraction(
    run: dict[str, Any],
    units: list[dict[str, Any]],
    key_terms: list[dict[str, str]],
    embedder: Embedder,
) -> dict[str, Any]:
    blocks = {(u["unit_id"], b["id"]): b["text"] for u in units for b in u["blocks"]}
    claims = [(r["unit"], c) for r in run["units"] for c in r["claims"]]
    supported = 0
    if claims:
        claim_vecs = await embedder.embed([c["text"] for _, c in claims])
        ev_texts = [" ".join(blocks[(u, b)] for b in c["blocks"]) for u, c in claims]
        ev_vecs = await embedder.embed(ev_texts)
        for i, (_u, c) in enumerate(claims):
            cos = float(np.dot(claim_vecs[i], ev_vecs[i]))
            if cos >= SUPPORT_COSINE and overlap(c["text"], ev_texts[i]) >= 0.3:
                supported += 1
    names = sorted(
        {n for r in run["units"] for c in r["concepts"] for n in [c["name"], *c["aliases"]]}
    )
    norm_names = {norm_term(n) for n in names}
    terms = [k["term"] for k in key_terms]
    lexical = [t for t in terms if norm_term(t) in norm_names]
    semantic: list[str] = []
    if names:
        tv, nv = await embedder.embed(terms), await embedder.embed(names)
        sims = tv @ nv.T
        semantic = [t for i, t in enumerate(terms) if sims[i].max() >= 0.85]
    found = sorted(set(lexical) | set(semantic))
    live = [r for r in run["units"] if not r["cache_hit"]]
    cit = sum(r["citations"] for r in run["units"])
    return {
        "units": len(run["units"]),
        "valid_outputs": sum(r["status"] == "valid" for r in run["units"]),
        "repaired": sum(r["repairs"] > 0 and r["status"] == "valid" for r in run["units"]),
        "citation_validity": round(
            sum(r["valid_citations"] for r in run["units"]) / max(1, cit), 3
        ),
        "claims": len(claims),
        "claims_per_unit": round(len(claims) / max(1, len(run["units"])), 1),
        "claim_support_rate": round(supported / max(1, len(claims)), 3),
        "concepts": len(names),
        "key_term_recall": round(len(found) / max(1, len(terms)), 3),
        "key_term_recall_lexical": round(len(lexical) / max(1, len(terms)), 3),
        "key_terms_missed": [t for t in terms if t not in found],
        "seconds_per_unit": round(sum(r["seconds"] for r in live) / max(1, len(live)), 1)
        if live
        else None,
        "output_tokens_per_second": round(
            sum(r["output_tokens"] for r in live) / max(0.1, sum(r["seconds"] for r in live)), 1
        )
        if live
        else None,
        "memory_after": run["memory"],
    }


# ----------------------------------------------------------------------------- task 2
async def evidence_packs(units: list[dict[str, Any]], embedder: Embedder) -> list[dict[str, Any]]:
    all_blocks = [b["text"] for u in units for b in u["blocks"] if len(b["text"].split()) >= 12]
    vecs = await embedder.embed(all_blocks)
    packs = []
    for concept in LESSON_CONCEPTS:
        q = await embedder.embed(
            [f"Instruct: Given a concept, retrieve passages that explain it\nQuery: {concept}"]
        )
        top = np.argsort(-(vecs @ q[0]))[:8]
        packs.append(
            {
                "concept": concept,
                "evidence": [{"id": f"E{i + 1}", "text": all_blocks[j]} for i, j in enumerate(top)],
            }
        )
    return packs


async def write_lessons(llm: LLM, model: str, packs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for pack in packs:
        ev = "\n".join(f"[{e['id']}] {e['text']}" for e in pack["evidence"])
        req = LLMRequest(
            operation="spike_lesson",
            model=model,
            system=LESSON_SYSTEM,
            prompt=f"Learner's goal: {LEARNER_GOAL}\nConcept: {pack['concept']}\n\nEvidence:\n{ev}",
            schema=Lesson,
            prompt_version=PROMPT_VERSION,
            num_ctx=8192,
            max_output_tokens=3072,
            temperature=0.3,
        )
        started = time.monotonic()
        before = llm.stats.output_tokens
        try:
            res = await llm.structured(req)
            lesson: Lesson | None = res.value
            status = "valid"
        except LLMOutputError as exc:
            lesson, status = exc.last_value, "failed"  # type: ignore[assignment]
        out.append(
            {
                "concept": pack["concept"],
                "status": status,
                "seconds": round(time.monotonic() - started, 1),
                "output_tokens": llm.stats.output_tokens - before,
                "lesson": lesson.model_dump() if lesson else None,
            }
        )
        print(f"  {model} lesson '{pack['concept']}' {status} {out[-1]['seconds']}s", flush=True)
    return out


async def score_lessons(
    lessons: list[dict[str, Any]], packs: list[dict[str, Any]], embedder: Embedder
) -> dict[str, Any]:
    stated = stated_cited = cited_ids = valid_ids = supported = checked = 0
    for item, pack in zip(lessons, packs, strict=True):
        lesson = item["lesson"]
        if not lesson:
            continue
        ev = {e["id"]: e["text"] for e in pack["evidence"]}
        parts = [*lesson["explanation"], lesson["example"], *lesson["common_mistakes"]]
        for part in parts:
            cited_ids += len(part["evidence"])
            good = [e for e in part["evidence"] if e in ev]
            valid_ids += len(good)
            if part["grounding"] == "stated":
                stated += 1
                if good:
                    stated_cited += 1
                    text = " ".join(ev[e] for e in good)
                    a, b = await embedder.embed([part["text"]]), await embedder.embed([text])
                    checked += 1
                    if float(a[0] @ b[0]) >= SUPPORT_COSINE:
                        supported += 1
    n = len(lessons)
    return {
        "lessons": n,
        "valid": sum(i["status"] == "valid" for i in lessons),
        "citation_validity": round(valid_ids / max(1, cited_ids), 3),
        "stated_parts_with_citation": round(stated_cited / max(1, stated), 3),
        "stated_part_support_rate": round(supported / max(1, checked), 3),
        "seconds_per_lesson": round(sum(i["seconds"] for i in lessons) / max(1, n), 1),
        "output_tokens_per_lesson": round(sum(i["output_tokens"] for i in lessons) / max(1, n)),
    }


# ----------------------------------------------------------------------------- main
async def main() -> None:
    out_path = Path(sys.argv[1])
    units = json.loads((FIXTURES / "ch1-units.json").read_text())
    key_terms = json.loads((FIXTURES / "ch1-key-terms.json").read_text())
    backend = OllamaBackend(OLLAMA)
    cache = DirCache(REPO / "services/ai/.data/spike-llm-cache")
    (REPO / "services/ai/.data/spike-llm-cache").mkdir(parents=True, exist_ok=True)
    embedder = Embedder(backend, EMBED, keep_alive=0)
    report: dict[str, Any] = {
        "prompt_version": PROMPT_VERSION,
        "extraction": {},
        "lessons": {},
        "raw": {},
    }

    # Evidence packs first (embedding model only), so generation runs one model at a time.
    packs = await evidence_packs(units, embedder)
    await embedder.unload()

    for model in MODELS:
        llm = LLM(backend, cache=cache, keep_alive="5m", max_repairs=2)
        print(f"== {model}: extraction", flush=True)
        run = await extract(llm, model, units)
        print(f"== {model}: lessons", flush=True)
        lessons = await write_lessons(llm, model, packs)
        report["raw"][model] = {"extraction": run, "lessons": lessons}
        await llm.unload_models()

    # Scoring needs only the embedding model.
    for model in MODELS:
        raw = report["raw"][model]
        report["extraction"][model] = await score_extraction(
            raw["extraction"], units, key_terms, embedder
        )
        report["lessons"][model] = await score_lessons(raw["lessons"], packs, embedder)
    await embedder.unload()
    report["packs"] = packs
    out_path.write_text(json.dumps(report, indent=1, ensure_ascii=False))
    print(
        json.dumps(
            {
                "extraction": {
                    m: {k: v for k, v in s.items() if k != "key_terms_missed"}
                    for m, s in report["extraction"].items()
                },
                "lessons": report["lessons"],
            },
            indent=1,
        )
    )


if __name__ == "__main__":
    asyncio.run(main())
