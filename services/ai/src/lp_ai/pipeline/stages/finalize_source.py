"""finalize_source: integrity checks, then atomically publish this version of the source by
pointing it at this job (the previous version stays served until this moment)."""

from typing import Any

from psycopg import AsyncConnection

from lp_ai.pipeline.context import StageContext, StageOutcome
from lp_ai.pipeline.errors import INTERNAL_ERROR, PipelineError
from lp_ai.pipeline.runner import remove_workdir


async def _count(conn: AsyncConnection[Any], sql: str, job_id: object) -> int:
    cur = await conn.execute(sql, (job_id,))
    row = await cur.fetchone()
    return int(row[0]) if row else 0


async def run(ctx: StageContext) -> StageOutcome:
    async def persist(conn: AsyncConnection[Any]) -> None:
        blocks = await _count(
            conn, "SELECT count(*) FROM source_blocks WHERE job_id = %s", ctx.job_id
        )
        if blocks < 1:
            raise PipelineError(INTERNAL_ERROR, "integrity check failed: no blocks for this job")
        # Hard gate (ROADMAP Phase 2): every block has a page and a non-empty box inside the page.
        bad = await _count(
            conn,
            """
            SELECT count(*) FROM source_blocks b
             WHERE b.job_id = %s AND (
               jsonb_array_length(b.bboxes) = 0
               OR EXISTS (
                 SELECT 1 FROM jsonb_array_elements(b.bboxes) box
                  LEFT JOIN source_pages p ON p.job_id = b.job_id AND p.page_index = (box->>'page')::int
                  WHERE p.page_index IS NULL
                     OR (box->>'x1')::real <= (box->>'x0')::real OR (box->>'y1')::real <= (box->>'y0')::real
                     OR (box->>'x0')::real < -2 OR (box->>'y0')::real < -2
                     OR (box->>'x1')::real > p.width_pt + 2 OR (box->>'y1')::real > p.height_pt + 2))
            """,
            ctx.job_id,
        )
        if bad:
            raise PipelineError(
                INTERNAL_ERROR, f"integrity check failed: {bad} blocks without a valid page box"
            )
        chunks = await _count(
            conn, "SELECT count(*) FROM source_chunks WHERE job_id = %s", ctx.job_id
        )
        unembedded = await _count(
            conn,
            "SELECT count(*) FROM source_chunks WHERE job_id = %s AND embedding IS NULL",
            ctx.job_id,
        )
        if chunks < 1 or unembedded:
            raise PipelineError(
                INTERNAL_ERROR,
                f"integrity check failed: {chunks} chunks, {unembedded} without embeddings",
            )
        # Hard gate (ROADMAP Phase 3): every claim cites at least one block of its own source
        # version, and no evidence points into another version.
        claims = await _count(conn, "SELECT count(*) FROM claims WHERE job_id = %s", ctx.job_id)
        uncited = await _count(
            conn,
            """
            SELECT count(*) FROM claims c
             WHERE c.job_id = %s AND NOT EXISTS (
               SELECT 1 FROM claim_evidence e JOIN source_blocks b ON b.id = e.block_id
                WHERE e.claim_id = c.id AND b.job_id = c.job_id)
            """,
            ctx.job_id,
        )
        foreign = await _count(
            conn,
            """
            SELECT count(*) FROM claims c JOIN claim_evidence e ON e.claim_id = c.id
              JOIN source_blocks b ON b.id = e.block_id
             WHERE c.job_id = %s AND b.job_id <> c.job_id
            """,
            ctx.job_id,
        )
        if claims < 1 or uncited or foreign:
            raise PipelineError(
                INTERNAL_ERROR,
                f"integrity check failed: {claims} claims, {uncited} without evidence in this "
                f"version, {foreign} evidence rows from another version",
            )
        await conn.execute(
            "UPDATE processing_jobs SET status = 'succeeded', finished_at = now(), updated_at = now() WHERE id = %s AND status = 'running'",
            (ctx.job_id,),
        )
        await conn.execute(
            "UPDATE sources SET active_job_id = %s, status = 'ready', updated_at = now() WHERE id = %s",
            (ctx.job_id, ctx.source.id),
        )

    # Scratch files (the PDF copy, parse checkpoints) are removed only after the commit succeeds.
    return StageOutcome(persist=persist, after_commit=remove_workdir(ctx.workdir))
