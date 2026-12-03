"""merge_in_book: concept mentions from every unit become book concepts (CURRICULUM_DESIGN §4.4).

Deterministic grouping by normalised name and alias, then a small model (Qwen3 4B) adjudicates
gray-zone pairs: concepts whose name + definition embed close together but share no name.
Writes `book_concepts`, `book_concept_claims` and `book_concept_edges`.
"""

import json
import time
from typing import Any, Literal

import numpy as np
from psycopg import AsyncConnection
from pydantic import BaseModel, Field

from lp_ai.infra.ids import uuid7
from lp_ai.llm.cache import S3Cache
from lp_ai.llm.calllog import DbCallLog
from lp_ai.llm.client import LLM, LLMOutputError, LLMRequest
from lp_ai.llm.embeddings import Embedder
from lp_ai.llm.factory import build_backend
from lp_ai.merging import (
    BookConcept,
    MentionIn,
    attach_claims,
    build_concepts,
    concept_text,
    depends_on_edges,
    group_by_name,
    heading_key,
    merge_concepts,
    normalize_name,
    score_salience,
)
from lp_ai.pipeline.context import StageContext, StageOutcome
from lp_ai.pipeline.errors import EXTRACTION_FAILED, PipelineError
from lp_ai.pipeline.stages.common import vector_literal
from lp_ai.worker.blocking import run_blocking

PROMPT_VERSION = "adjudicate-1"
#: Cosine of name + definition above which two differently named concepts may be one.
GRAY_COSINE = 0.85
MAX_PAIRS = 200
PAIRS_PER_CALL = 10


class PairVerdict(BaseModel):
    pair: int
    relation: Literal["same", "a_part_of_b", "b_part_of_a", "different"]


class Verdicts(BaseModel):
    verdicts: list[PairVerdict] = Field(max_length=PAIRS_PER_CALL)


SYSTEM = """You compare pairs of concepts from the same book.
For each pair answer:
- "same": two names for one concept (a synonym, an abbreviation, a rewording)
- "a_part_of_b": A is a kind, component or special case of B
- "b_part_of_a": B is a kind, component or special case of A
- "different": related or not, they are distinct concepts
Judge by the definitions, not only the names. Return JSON only."""


def _describe(c: BookConcept, definitions: dict[tuple[int, int], str]) -> str:
    text = concept_text(c, definitions)
    return c.name if text == c.name else text


async def _get_json(ctx: StageContext, stage: str, name: str) -> Any:
    raw = await run_blocking(ctx.storage.get_bytes, f"{ctx.output_prefix(stage)}/{name}")
    if raw is None:
        raise PipelineError(EXTRACTION_FAILED, f"{stage} output ({name}) is missing")
    return json.loads(raw)


async def run(ctx: StageContext) -> StageOutcome:
    started = time.monotonic()
    extracted = await _get_json(ctx, "extract", "mentions.json")
    units = await _get_json(ctx, "segment", "units.json")
    chapter_of_unit = {u["ordinal"]: (u["section_path"] or [""])[0] for u in units}

    async with ctx.db.connection() as conn:
        cur = await conn.execute(
            "SELECT id, unit_ordinal, ordinal, text, claim_type::text FROM claims WHERE job_id = %s",
            (ctx.job_id,),
        )
        claim_rows = await cur.fetchall()
        cur = await conn.execute(
            "SELECT term FROM source_index_terms WHERE job_id = %s", (ctx.job_id,)
        )
        index_terms = [r[0] for r in await cur.fetchall()]
        cur = await conn.execute(
            """
            SELECT text FROM source_blocks WHERE job_id = %s AND kind = 'heading'
            UNION SELECT title FROM source_sections WHERE job_id = %s
            """,
            (ctx.job_id, ctx.job_id),
        )
        headings = [r[0] for r in await cur.fetchall()]
    claim_id = {(u, o): i for i, u, o, _t, _ty in claim_rows}
    claim_type = {(u, o): ty for _i, u, o, _t, ty in claim_rows}
    definitions = {(u, o): t for _i, u, o, t, ty in claim_rows if ty == "definition"}

    mentions = [
        MentionIn(
            unit=m["unit"],
            name=m["name"],
            aliases=tuple(m["aliases"]),
            kind=m["kind"],
            introduced_here=m["introduced_here"],
            depends_on=tuple(m["depends_on"]),
            definition_claim=m["definition_claim"],
            first_block=m["first_block"],
        )
        for m in extracted["mentions"]
    ]
    concepts = build_concepts(mentions, group_by_name(mentions))
    attach_claims(
        concepts,
        [
            (c["unit"], c["ordinal"], c["concepts"])
            for c in extracted["claims"]
            if (c["unit"], c["ordinal"]) in claim_id
        ],
    )
    concepts = [c for c in concepts if c.claims or c.defined]
    lexical_groups = len(concepts)

    # Gray zone: embed every concept (stored for alignment in Phase 4), compare candidates.
    backend = build_backend(ctx.settings)
    embedder = Embedder(backend, ctx.settings.embedding_model, keep_alive="2m")
    try:
        vecs = await embedder.embed([concept_text(c, definitions) for c in concepts])
    finally:
        await embedder.unload()
    await ctx.progress(20)
    candidates = [
        i for i, c in enumerate(concepts) if c.defined or len(c.members) >= 2 or len(c.claims) >= 2
    ]
    pairs: list[tuple[float, int, int]] = []
    if len(candidates) > 1:
        sub = vecs[candidates]
        sims = sub @ sub.T
        rows, cols = np.where(np.triu(sims, k=1) >= GRAY_COSINE)
        for r, c in zip(rows.tolist(), cols.tolist(), strict=True):
            a, b = candidates[r], candidates[c]
            if not (concepts[a].keys & concepts[b].keys):
                pairs.append((float(sims[r, c]), a, b))
    pairs.sort(key=lambda p: (-p[0], p[1], p[2]))
    gray_found = len(pairs)
    pairs = pairs[:MAX_PAIRS]

    llm = LLM(
        backend,
        cache=S3Cache(ctx.storage, ctx.settings.llm_cache_prefix),
        log=DbCallLog(ctx.db, job_id=ctx.job_id, stage=ctx.stage, provider=backend.name),
        keep_alive=ctx.settings.llm_keep_alive,
    )
    model = ctx.settings.model_for("adjudicate")
    same: list[tuple[int, int]] = []
    part_of: list[tuple[int, int]] = []  # (part, whole)
    failed_batches = 0
    try:
        for start in range(0, len(pairs), PAIRS_PER_CALL):
            ctx.checkpoint()
            batch = pairs[start : start + PAIRS_PER_CALL]
            prompt = "\n".join(
                f"{n}. A: {_describe(concepts[a], definitions)}\n   B: {_describe(concepts[b], definitions)}"
                for n, (_s, a, b) in enumerate(batch, 1)
            )

            def check(v: Verdicts, size: int = len(batch)) -> list[str]:
                bad = [x.pair for x in v.verdicts if not 1 <= x.pair <= size]
                return [f"pair numbers must be 1-{size}; got {bad}"] if bad else []

            req = LLMRequest(
                operation="adjudicate",
                model=model,
                system=SYSTEM,
                prompt=prompt,
                schema=Verdicts,
                prompt_version=PROMPT_VERSION,
                num_ctx=4096,
                max_output_tokens=600,
            )
            try:
                verdicts = (await llm.structured(req, check)).value.verdicts
            except LLMOutputError:
                failed_batches += 1
                continue
            for v in verdicts:
                _s, a, b = batch[v.pair - 1]
                if v.relation == "same":
                    same.append((a, b))
                elif v.relation == "a_part_of_b":
                    part_of.append((a, b))
                elif v.relation == "b_part_of_a":
                    part_of.append((b, a))
            await ctx.progress(20 + 70 * (start + len(batch)) / max(1, len(pairs)))
    finally:
        await llm.unload_models()

    keep_vec = {id(c): vecs[i] for i, c in enumerate(concepts)}
    concepts, new_index = merge_concepts(concepts, same)
    part_edges: dict[tuple[int, int], int] = {}
    for a, b in part_of:
        na, nb = new_index[a], new_index[b]
        if na != nb:
            part_edges[(na, nb)] = part_edges.get((na, nb), 0) + 1

    index_keys = {normalize_name(t.split(",")[0]) for t in index_terms}
    heading_keys = {heading_key(h) for h in headings if h}
    score_salience(
        concepts,
        index_keys=index_keys - {""},
        heading_keys=heading_keys - {""},
        chapter_of_unit=chapter_of_unit,
    )
    dep_edges = depends_on_edges(concepts, mentions_for(concepts, mentions))

    ids = [uuid7() for _ in concepts]
    concept_rows = [
        (
            ids[i],
            ctx.job_id,
            ctx.source.id,
            c.name,
            c.normalized,
            c.aliases,
            c.kind,
            c.salience,
            c.in_graph,
            c.first_block,
            len(c.members),
            vector_literal(keep_vec[id(c)].tolist()),
        )
        for i, c in enumerate(concepts)
    ]
    link_rows = [
        (ids[i], claim_id[key], claim_type[key])
        for i, c in enumerate(concepts)
        for key in sorted(c.claims)
        if key in claim_id
    ]
    edge_rows = [
        (ctx.job_id, ids[a], ids[b], "prerequisite", "depends_on", float(n))
        for (a, b), n in sorted(dep_edges.items())
    ] + [
        (ctx.job_id, ids[a], ids[b], "part_of", "adjudicated", float(n))
        for (a, b), n in sorted(part_edges.items())
    ]

    async def persist(conn: AsyncConnection[Any]) -> None:
        await conn.execute("DELETE FROM book_concepts WHERE job_id = %s", (ctx.job_id,))
        async with conn.cursor() as cur:
            await cur.executemany(
                """
                INSERT INTO book_concepts (id, job_id, source_id, name, normalized_name, aliases, kind,
                  salience, in_graph, first_block_id, mention_count, embedding)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::vector)
                """,
                concept_rows,
            )
            await cur.executemany(
                "INSERT INTO book_concept_claims (book_concept_id, claim_id, role) VALUES (%s, %s, %s)",
                link_rows,
            )
            await cur.executemany(
                """
                INSERT INTO book_concept_edges (job_id, from_id, to_id, kind, origin, weight)
                VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING
                """,
                edge_rows,
            )

    return StageOutcome(
        persist=persist,
        metrics={
            "mentions": len(mentions),
            "lexical_groups": lexical_groups,
            "gray_pairs_found": gray_found,
            "gray_pairs_judged": len(pairs),
            "merged_same": len(same),
            "part_of": len(part_edges),
            "adjudication_failed_batches": failed_batches,
            "book_concepts": len(concepts),
            "in_graph": sum(c.in_graph for c in concepts),
            "defined": sum(c.defined for c in concepts),
            "prerequisite_edges": len(dep_edges),
            "adjudicator": model,
            "llm": llm.stats.as_json(),
            "seconds": round(time.monotonic() - started, 1),
        },
    )


def mentions_for(concepts: list[BookConcept], mentions: list[MentionIn]) -> list[MentionIn]:
    """Concepts dropped for having no claims leave mention indexes unowned; depends_on_edges
    needs an owner for every mention, so those mentions are left out."""
    owned = {m for c in concepts for m in c.members}
    keep = sorted(owned)
    remap = {old: new for new, old in enumerate(keep)}
    for c in concepts:
        c.members = [remap[m] for m in c.members]
    return [mentions[i] for i in keep]
