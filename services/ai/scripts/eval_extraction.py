"""Phase 3 eval harness v1 (docs/EVALUATION.md): extraction quality for one processed source.

Metrics:
- **Concept recall** against the book's own Key Terms (author-written; read from the PDF: each
  entry's term is the bold run in the Key Terms sections, which are kept out of extraction).
- **Definition accuracy**: for recalled terms with a definition, an LLM judge compares the
  extracted definition with the author's (same meaning / partly / no).
- **Claim support**: an LLM judge reads a sample of claims with their cited text (independent of
  the pipeline's own embedding + word-overlap check).
- **Duplicate rate**: in-graph concepts paired with their nearest neighbour; the judge says
  whether they are the same concept (a missed merge).
- **Time** per stage and per unit, from the job's stage metrics.

Usage: uv run python scripts/eval_extraction.py SOURCE_ID OUT.json [--sample 40] [--private]
`--private` (your own books) writes aggregates only: no terms, claims or book text.
"""

import argparse
import asyncio
import ctypes
import json
import random
import re
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import numpy as np
import psycopg
import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c
from pydantic import BaseModel

from lp_ai.config import get_settings
from lp_ai.infra.storage import Storage
from lp_ai.llm.cache import S3Cache
from lp_ai.llm.client import LLM, LLMOutputError, LLMRequest
from lp_ai.llm.embeddings import Embedder
from lp_ai.llm.factory import build_backend
from lp_ai.merging import name_keys, normalize_name

PROMPT_VERSION = "eval-extraction-1"
SEMANTIC_MATCH = 0.85
KEY_TERMS = re.compile(r"^key terms$", re.IGNORECASE)


# ----------------------------------------------------------------------------- reference terms
def _is_bold(tp: Any, i: int) -> bool:
    if pdfium_c.FPDFText_GetFontWeight(tp.raw, i) >= 600:
        return True
    buf = ctypes.create_string_buffer(128)
    flags = ctypes.c_int()
    pdfium_c.FPDFText_GetFontInfo(tp.raw, i, buf, 128, flags)
    return b"Bold" in buf.value or b"bold" in buf.value


def bold_runs(page: Any, box: dict[str, float]) -> list[tuple[str, str]]:
    """(term, definition) pairs inside one block's box: a term is a run of bold characters, its
    definition the regular text up to the next bold run."""
    height = page.get_height()
    tp = page.get_textpage()
    n = tp.count_chars()
    pairs: list[tuple[str, str]] = []
    term: list[str] = []
    definition: list[str] = []
    left, right, bottom, top = (ctypes.c_double() for _ in range(4))
    for i in range(n):
        pdfium_c.FPDFText_GetCharBox(tp.raw, i, left, right, bottom, top)
        y0, y1 = height - top.value, height - bottom.value
        if not (
            box["x0"] - 2 <= left.value <= box["x1"] + 2
            and box["y0"] - 2 <= y0
            and y1 <= box["y1"] + 2
        ):
            continue
        ch = chr(pdfium_c.FPDFText_GetUnicode(tp.raw, i))
        bold = _is_bold(tp, i)
        if bold and ch.strip():
            if definition and term:
                pairs.append(("".join(term), "".join(definition)))
                term, definition = [], []
            term.append(ch)
        elif term and (definition or not ch.isspace()):
            definition.append(ch)
        elif term:
            term.append(ch)  # a space inside or right after the term
    if term:
        pairs.append(("".join(term), "".join(definition)))
    tp.close()
    return [(" ".join(t.split()), " ".join(d.split())) for t, d in pairs if t.strip()]


def reference_terms(pdf: Any, blocks: list[tuple[list[dict[str, Any]]]]) -> list[dict[str, str]]:
    seen: dict[str, dict[str, str]] = {}
    for (bboxes,) in blocks:
        for box in bboxes:
            for term, definition in bold_runs(pdf[box["page"]], box):
                key = normalize_name(term)
                if key and key not in seen and len(term) < 80:
                    seen[key] = {"term": term, "definition": definition}
    return list(seen.values())


# ----------------------------------------------------------------------------- judges
class SameMeaning(BaseModel):
    verdict: Literal["same", "partly", "different"]


class Supported(BaseModel):
    verdict: Literal["supported", "partly", "unsupported"]


class SameConcept(BaseModel):
    verdict: Literal["same", "different"]


async def judge(llm: LLM, model: str, op: str, system: str, prompt: str, schema: Any) -> str | None:
    req = LLMRequest(
        operation=op,
        model=model,
        system=system,
        prompt=prompt,
        schema=schema,
        prompt_version=PROMPT_VERSION,
        num_ctx=4096,
        max_output_tokens=60,
        temperature=0.0,
    )
    try:
        return str((await llm.structured(req)).value.verdict)
    except LLMOutputError:
        return None


def share(values: list[str | None], good: str) -> dict[str, Any]:
    done = [v for v in values if v is not None]
    counts = {k: done.count(k) for k in sorted(set(done))}
    return {
        "n": len(done),
        "rate": round(done.count(good) / max(1, len(done)), 3),
        "counts": counts,
    }


# ----------------------------------------------------------------------------- main
async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("source_id")
    ap.add_argument("out", type=Path)
    ap.add_argument("--sample", type=int, default=40)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--private", action="store_true")
    args = ap.parse_args()
    settings = get_settings()
    storage = Storage(settings)
    rng = random.Random(args.seed)

    async with await psycopg.AsyncConnection.connect(str(settings.database_url)) as conn:
        row = await (
            await conn.execute(
                "SELECT storage_key, active_job_id, page_count FROM sources WHERE id = %s",
                (args.source_id,),
            )
        ).fetchone()
        if not row or not row[1]:
            raise SystemExit("source not found or not processed")
        key, job_id, pages = row
        kt_blocks = await (
            await conn.execute(
                """
                SELECT b.bboxes FROM source_blocks b JOIN source_sections s ON s.id = b.section_id
                 WHERE b.job_id = %s AND b.kind <> 'heading' AND s.title ~* '^key terms$'
                 ORDER BY b.ordinal
                """,
                (job_id,),
            )
        ).fetchall()
        concepts = await (
            await conn.execute(
                """
                SELECT k.id, k.name, k.aliases, k.in_graph, k.embedding::text,
                       (SELECT c.text FROM book_concept_claims l JOIN claims c ON c.id = l.claim_id
                         WHERE l.book_concept_id = k.id AND l.role = 'definition'
                         ORDER BY c.support DESC NULLS LAST LIMIT 1)
                  FROM book_concepts k WHERE k.job_id = %s
                """,
                (job_id,),
            )
        ).fetchall()
        claims = await (
            await conn.execute(
                """
                SELECT c.id, c.text, c.grounding::text, string_agg(b.text, ' ' ORDER BY b.ordinal)
                  FROM claims c JOIN claim_evidence e ON e.claim_id = c.id
                  JOIN source_blocks b ON b.id = e.block_id
                 WHERE c.job_id = %s GROUP BY c.id
                """,
                (job_id,),
            )
        ).fetchall()
        stages = await (
            await conn.execute(
                "SELECT stage, metrics FROM processing_stages WHERE job_id = %s ORDER BY position",
                (job_id,),
            )
        ).fetchall()

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "book.pdf"
        storage.download(key, path)
        terms = reference_terms(pdfium.PdfDocument(path), kt_blocks)

    backend = build_backend(settings)
    embedder = Embedder(backend, settings.embedding_model)
    llm = LLM(backend, cache=S3Cache(storage, settings.llm_cache_prefix))
    judge_model = settings.model_for("judge")
    result: dict[str, Any] = {
        "source": "private" if args.private else args.source_id,
        "date": datetime.now(UTC).date().isoformat(),
        "pages": pages,
        "judge": judge_model,
        "book_concepts": len(concepts),
        "in_graph": sum(1 for c in concepts if c[3]),
        # Concepts with a linked claim the model typed "definition" (not merge's stricter `defined`).
        "with_definition_claim": sum(1 for c in concepts if c[5]),
        "claims": len(claims),
        "stated_share": round(sum(c[2] == "stated" for c in claims) / max(1, len(claims)), 3),
    }

    # Concept recall
    vecs = np.array([json.loads(c[4]) for c in concepts], dtype=np.float32)
    vecs /= np.maximum(np.linalg.norm(vecs, axis=1, keepdims=True), 1e-12)
    if terms:
        owner: dict[str, int] = {}
        for i, c in enumerate(concepts):
            for k in name_keys(c[1], c[2]):
                owner.setdefault(k, i)
        term_vecs = await embedder.embed([t["term"] for t in terms])
        name_vecs = await embedder.embed([c[1] for c in concepts])
        sims = term_vecs @ name_vecs.T
        matches: list[int | None] = []
        for ti, t in enumerate(terms):
            lex = next((owner[k] for k in name_keys(t["term"]) if k in owner), None)
            j = int(np.argmax(sims[ti]))
            matches.append(lex if lex is not None else j if sims[ti, j] >= SEMANTIC_MATCH else None)
        found = [m is not None for m in matches]
        in_graph = [m is not None and bool(concepts[m][3]) for m in matches]
        result["recall"] = {
            "reference_terms": len(terms),
            "recall": round(sum(found) / len(terms), 3),
            "recall_in_graph": round(sum(in_graph) / len(terms), 3),
        }
        if not args.private:
            result["recall"]["missed"] = [
                t["term"] for t, f in zip(terms, found, strict=True) if not f
            ]

        # Definition accuracy (judge) on recalled terms whose concept has a definition
        pairs = [
            (t, concepts[m][5])
            for t, m in zip(terms, matches, strict=True)
            if m is not None and concepts[m][5]
        ]
        sample = rng.sample(pairs, min(args.sample, len(pairs)))
        verdicts = [
            await judge(
                llm,
                judge_model,
                "eval_definition",
                "Compare an extracted definition with the author's glossary definition. "
                '"same": same meaning; "partly": overlaps but misses or adds something important; '
                '"different": another meaning. Return JSON only.',
                f"Term: {t['term']}\nAuthor's definition: {t['definition']}\nExtracted: {d}",
                SameMeaning,
            )
            for t, d in sample
        ]
        result["definition_accuracy"] = share(verdicts, "same") | {
            "same_or_partly": round(
                sum(v in {"same", "partly"} for v in verdicts) / max(1, len(verdicts)), 3
            ),
            "recalled_with_definition": len(pairs),
        }
    else:
        result["recall"] = {"reference_terms": 0, "note": "no Key Terms sections in this source"}

    # Claim support (judge)
    sample_claims = rng.sample(claims, min(args.sample, len(claims)))
    verdicts = [
        await judge(
            llm,
            judge_model,
            "eval_support",
            'Does the passage support the claim? "supported": the passage says it; "partly": '
            'part of it, or with a different emphasis; "unsupported": the passage does not say it. '
            "Return JSON only.",
            f"Passage: {evidence[:3000]}\n\nClaim: {text}",
            Supported,
        )
        for _id, text, _g, evidence in sample_claims
    ]
    result["claim_support"] = share(verdicts, "supported") | {
        "by_grounding": {
            g: share(
                [v for v, c in zip(verdicts, sample_claims, strict=True) if c[2] == g], "supported"
            )
            for g in ("stated", "interpretation")
        }
    }

    # Duplicate rate among in-graph concepts (nearest neighbour judged)
    graph = [i for i, c in enumerate(concepts) if c[3]]
    if len(graph) > 1:
        sub = vecs[graph]
        sims = sub @ sub.T
        np.fill_diagonal(sims, -1)
        sample_idx = rng.sample(range(len(graph)), min(args.sample, len(graph)))
        verdicts = []
        nn_cos = []
        for si in sample_idx:
            j = int(np.argmax(sims[si]))
            nn_cos.append(float(sims[si, j]))
            a, b = concepts[graph[si]], concepts[graph[j]]
            verdicts.append(
                await judge(
                    llm,
                    judge_model,
                    "eval_duplicate",
                    'Are A and B the same concept under two names? "same" or "different". '
                    "Return JSON only.",
                    f"A: {a[1]} — {a[5] or '(no definition)'}\nB: {b[1]} — {b[5] or '(no definition)'}",
                    SameConcept,
                )
            )
        result["duplicate_rate"] = share(verdicts, "same") | {
            "nearest_neighbour_cosine_median": round(float(np.median(nn_cos)), 3)
        }

    await llm.unload_models()
    await embedder.unload()
    metrics = {s: m for s, m in stages}
    ext = metrics.get("extract") or {}
    result["time"] = {
        "extract_seconds": ext.get("seconds"),
        "seconds_per_live_unit": ext.get("seconds_per_live_unit"),
        "merge_seconds": (metrics.get("merge_in_book") or {}).get("seconds"),
        "units": ext.get("units"),
        "unit_status": ext.get("unit_status"),
    }
    result["pipeline"] = {
        "extract": {
            k: ext.get(k)
            for k in ("grounding", "dropped", "blocks_excluded", "units_skipped", "llm")
        },
        "merge_in_book": metrics.get("merge_in_book"),
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps({k: v for k, v in result.items() if k not in {"pipeline"}}, indent=2)[:4000])


if __name__ == "__main__":
    asyncio.run(main())
