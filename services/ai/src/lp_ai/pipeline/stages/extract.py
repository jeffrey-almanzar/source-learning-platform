"""extract: concept mentions and cited claims, one LLM call per analysis unit (CURRICULUM_DESIGN
§4.3), then a support check of every claim against its cited text (§7.3).

Resumable at unit granularity: every validated answer is cached by content hash (S3), so a retry
after a worker crash or an Ollama restart replays the finished units in seconds. Units run in
book order because each prompt carries the running glossary of names extracted so far.

Writes `claims` and `claim_evidence`; the concept mentions go to `mentions.json` for
merge_in_book. Models load one at a time (ADR-008): the 8B is unloaded before the embedder.
"""

import json
import time
from dataclasses import asdict
from typing import Any

import numpy as np
from psycopg import AsyncConnection
from psycopg.rows import dict_row

from lp_ai.extraction import (
    PROMPT_VERSION,
    SYSTEM,
    PreparedUnit,
    SectionExtraction,
    UnitBlock,
    UnitResult,
    prepare_unit,
    render_prompt,
    salvage,
    validator,
)
from lp_ai.grounding import Support, judge_support, overlap, support_score
from lp_ai.llm.cache import S3Cache
from lp_ai.llm.calllog import DbCallLog
from lp_ai.llm.client import LLM, LLMOutputError, LLMRequest
from lp_ai.llm.embeddings import Embedder
from lp_ai.llm.factory import build_backend
from lp_ai.pipeline.context import StageContext, StageOutcome
from lp_ai.pipeline.errors import EXTRACTION_EMPTY, EXTRACTION_FAILED, PipelineError
from lp_ai.pipeline.stages.common import vector_literal
from lp_ai.worker.blocking import run_blocking

#: More failed units than this and the stage fails (a retry re-runs only those units).
MAX_FAILED_SHARE = 0.2
MAX_OUTPUT_TOKENS = 4096


async def load_units(ctx: StageContext) -> list[PreparedUnit]:
    raw = await run_blocking(ctx.storage.get_bytes, f"{ctx.output_prefix('segment')}/units.json")
    if raw is None:
        raise PipelineError(
            EXTRACTION_FAILED, "segment output (units.json) is missing", retryable=False
        )
    units = json.loads(raw)
    async with ctx.db.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        await cur.execute(
            """
            SELECT b.id, b.ordinal, b.kind::text AS kind, b.text, b.ocr, s.path,
                   coalesce(p.has_text_layer, false) AS has_text_layer
              FROM source_blocks b
              JOIN source_sections s ON s.id = b.section_id
              LEFT JOIN source_pages p ON p.job_id = b.job_id AND p.page_index = b.page_start
             WHERE b.job_id = %s
            """,
            (ctx.job_id,),
        )
        rows = {r["id"]: r for r in await cur.fetchall()}
    prepared = []
    for u in units:
        blocks = [
            UnitBlock(
                id=r["id"],
                ordinal=r["ordinal"],
                kind=r["kind"],
                text=r["text"],
                ocr=r["ocr"],
                page_has_text_layer=r["has_text_layer"],
                section_path=tuple(r["path"]),
            )
            for bid in u["block_ids"]
            if (r := rows.get(bid))
        ]
        prepared.append(prepare_unit(u["ordinal"], list(u["section_path"]), blocks))
    return prepared


def _add(total: dict[str, int], part: dict[str, int]) -> None:
    for k, v in part.items():
        total[k] = total.get(k, 0) + v


async def run(ctx: StageContext) -> StageOutcome:
    started = time.monotonic()
    units = await load_units(ctx)
    block_text = {b.id: b.text for u in units for b in u.blocks}
    backend = build_backend(ctx.settings)
    llm = LLM(
        backend,
        cache=S3Cache(ctx.storage, ctx.settings.llm_cache_prefix),
        log=DbCallLog(ctx.db, job_id=ctx.job_id, stage=ctx.stage, provider=backend.name),
        keep_alive=ctx.settings.llm_keep_alive,
    )
    model = ctx.settings.model_for("extract")

    glossary: list[str] = []
    known: set[str] = set()
    results: list[UnitResult] = []
    try:
        for i, unit in enumerate(units):
            ctx.checkpoint()
            if unit.skip_reason:
                results.append(UnitResult(unit.ordinal, [], [], {}, "skipped"))
                continue
            req = LLMRequest(
                operation="extract",
                model=model,
                system=SYSTEM,
                prompt=render_prompt(unit, glossary),
                schema=SectionExtraction,
                prompt_version=PROMPT_VERSION,
                num_ctx=ctx.settings.llm_num_ctx,
                max_output_tokens=MAX_OUTPUT_TOKENS,
            )
            try:
                res = await llm.structured(req, validator(unit))
                status = (
                    "cached" if res.cache_hit else "repaired" if res.repair_attempts else "valid"
                )
                result = salvage(unit, res.value, status)
            except LLMOutputError as exc:
                if isinstance(exc.last_value, SectionExtraction):
                    result = salvage(unit, exc.last_value, "salvaged")
                else:
                    result = UnitResult(unit.ordinal, [], [], {}, "failed")
            for m in result.mentions:
                if m.name.lower() not in known:
                    known.add(m.name.lower())
                    glossary.append(m.name)
            results.append(result)
            await ctx.progress(90 * (i + 1) / len(units))
    finally:
        await llm.unload_models()
    llm_seconds = time.monotonic() - started

    attempted = [r for r in results if r.status != "skipped"]
    failed = [r for r in attempted if r.status == "failed"]
    if attempted and len(failed) / len(attempted) > MAX_FAILED_SHARE:
        raise PipelineError(
            EXTRACTION_FAILED,
            f"{len(failed)} of {len(attempted)} units produced no valid extraction",
            retryable=True,
        )
    flat = [(r, c) for r in results for c in r.claims]
    if not flat:
        raise PipelineError(EXTRACTION_EMPTY, "no claims could be extracted from this source")

    # Support check (§7.3): cosine between the claim and its cited text, plus word overlap.
    ctx.checkpoint()
    evidence = [" ".join(block_text[b] for b in c.block_ids) for _r, c in flat]
    embedder = Embedder(backend, ctx.settings.embedding_model, keep_alive="2m")
    try:
        claim_vecs = await embedder.embed([c.text for _r, c in flat])
        await ctx.progress(95)
        evidence_vecs = await embedder.embed(evidence)
    finally:
        await embedder.unload()
    cosines = np.sum(claim_vecs * evidence_vecs, axis=1)

    rows: list[tuple[Any, ...]] = []
    evidence_rows: list[tuple[int, int, int]] = []
    kept: set[tuple[int, int]] = set()
    grounding_counts = {"stated": 0, "interpretation": 0}
    dropped: dict[str, int] = {}
    for (r, c), cos, vec, ev in zip(flat, cosines, claim_vecs, evidence, strict=True):
        verdict = judge_support(float(cos), overlap(c.text, ev))
        if verdict is Support.UNRELATED:
            dropped["unsupported"] = dropped.get("unsupported", 0) + 1
            continue
        grounding = (
            "stated" if verdict is Support.SUPPORTED and c.stance == "stated" else "interpretation"
        )
        grounding_counts[grounding] += 1
        kept.add((r.unit, c.ordinal))
        rows.append(
            (
                ctx.job_id,
                ctx.source.id,
                r.unit,
                c.ordinal,
                c.text,
                c.type,
                c.conditions,
                grounding,
                support_score(float(cos), overlap(c.text, ev)),
                vector_literal(vec.tolist()),
            )
        )
        evidence_rows.extend((r.unit, c.ordinal, b) for b in c.block_ids)

    # For merge_in_book: concept mentions (a definition whose claim was dropped no longer
    # counts) and the concept names each kept claim is about.
    mentions = []
    claim_concepts: list[dict[str, Any]] = []
    for r in results:
        claims_by_ordinal = {c.ordinal: c for c in r.claims if (r.unit, c.ordinal) in kept}
        for m in r.mentions:
            item = asdict(m)
            if m.definition_claim not in claims_by_ordinal:
                item["definition_claim"] = None
            mentions.append(item)
        claim_concepts.extend(
            {"unit": r.unit, "ordinal": c.ordinal, "type": c.type, "concepts": c.concepts}
            for c in claims_by_ordinal.values()
        )
        _add(dropped, r.dropped)
    await run_blocking(
        ctx.storage.put_bytes,
        f"{ctx.output_prefix()}/mentions.json",
        json.dumps(
            {
                "prompt_version": PROMPT_VERSION,
                "model": model,
                "mentions": mentions,
                "claims": claim_concepts,
            },
            ensure_ascii=False,
        ).encode(),
        "application/json",
    )

    async def persist(conn: AsyncConnection[Any]) -> None:
        await conn.execute("DELETE FROM claims WHERE job_id = %s", (ctx.job_id,))
        async with conn.cursor() as cur:
            await cur.executemany(
                """
                INSERT INTO claims (job_id, source_id, unit_ordinal, ordinal, text, claim_type,
                                    conditions, grounding, support, embedding)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s::vector)
                """,
                rows,
            )
            await cur.execute(
                "SELECT unit_ordinal, ordinal, id FROM claims WHERE job_id = %s", (ctx.job_id,)
            )
            ids = {(u, o): i for u, o, i in await cur.fetchall()}
            await cur.executemany(
                "INSERT INTO claim_evidence (claim_id, block_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                [(ids[(u, o)], b) for u, o, b in evidence_rows],
            )

    statuses: dict[str, int] = {}
    excluded: dict[str, int] = {}
    skipped: dict[str, int] = {}
    for u in units:
        _add(excluded, u.excluded)
        if u.skip_reason:
            skipped[u.skip_reason] = skipped.get(u.skip_reason, 0) + 1
    for r in results:
        statuses[r.status] = statuses.get(r.status, 0) + 1
    live = [r for r in attempted if r.status not in {"cached"}]
    return StageOutcome(
        persist=persist,
        metrics={
            "model": model,
            "prompt_version": PROMPT_VERSION,
            "units": len(units),
            "unit_status": statuses,
            "units_skipped": skipped,
            "blocks_excluded": excluded,
            "claims": len(rows),
            "grounding": grounding_counts,
            "dropped": dropped,
            "mentions": len(mentions),
            "llm": llm.stats.as_json(),
            "seconds": round(time.monotonic() - started, 1),
            "seconds_per_live_unit": round(llm.stats.latency_ms / 1000 / max(1, len(live)), 1),
            "llm_phase_seconds": round(llm_seconds, 1),
        },
    )
