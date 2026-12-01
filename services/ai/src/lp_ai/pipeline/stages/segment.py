"""segment: retrieval chunks (persisted, for hybrid search) and analysis units (an artifact the
Phase 3 extraction stage reads), both built from whole blocks (CURRICULUM_DESIGN §4.2)."""

import json
from dataclasses import asdict
from typing import Any

from psycopg import AsyncConnection
from psycopg.rows import dict_row

from lp_ai.pipeline.context import StageContext, StageOutcome
from lp_ai.segmenting import SegBlock, SegSection, analysis_units, retrieval_chunks
from lp_ai.worker.blocking import run_blocking


async def run(ctx: StageContext) -> StageOutcome:
    async with ctx.db.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        await cur.execute(
            "SELECT id, ordinal, level, title, path, role, parent_id FROM source_sections WHERE job_id = %s ORDER BY ordinal",
            (ctx.job_id,),
        )
        section_rows = await cur.fetchall()
        await cur.execute(
            """
            SELECT b.id, b.ordinal, s.ordinal AS section, b.kind::text AS kind, b.text, b.token_count
              FROM source_blocks b JOIN source_sections s ON s.id = b.section_id
             WHERE b.job_id = %s ORDER BY b.ordinal
            """,
            (ctx.job_id,),
        )
        block_rows = await cur.fetchall()
    ordinal_of = {r["id"]: r["ordinal"] for r in section_rows}
    section_id = {r["ordinal"]: r["id"] for r in section_rows}
    sections = [
        SegSection(
            r["ordinal"],
            r["level"],
            r["title"],
            tuple(r["path"]),
            r["role"],
            ordinal_of.get(r["parent_id"]),
        )
        for r in section_rows
    ]
    blocks = [
        SegBlock(r["id"], r["ordinal"], r["section"], r["kind"], r["text"], r["token_count"])
        for r in block_rows
    ]
    chunks = retrieval_chunks(blocks, sections, ctx.settings.retrieval_chunk_tokens)
    units = analysis_units(blocks, sections, ctx.settings.analysis_unit_tokens)
    await run_blocking(
        ctx.storage.put_bytes,
        f"{ctx.output_prefix()}/units.json",
        json.dumps([asdict(u) for u in units], ensure_ascii=False).encode(),
        "application/json",
    )

    async def persist(conn: AsyncConnection[Any]) -> None:
        await conn.execute("DELETE FROM source_chunks WHERE job_id = %s", (ctx.job_id,))
        async with conn.cursor() as cur:
            await cur.executemany(
                """
                INSERT INTO source_chunks (job_id, source_id, section_id, ordinal, block_from, block_to, text, token_count)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                [
                    (
                        ctx.job_id,
                        ctx.source.id,
                        section_id[c.section],
                        c.ordinal,
                        c.block_ids[0],
                        c.block_ids[-1],
                        c.text,
                        c.tokens,
                    )
                    for c in chunks
                ],
            )

    return StageOutcome(
        persist=persist,
        metrics={
            "chunks": len(chunks),
            "units": len(units),
            "unit_tokens_max": max((u.tokens for u in units), default=0),
            "excluded_blocks": len(blocks) - sum(len(u.block_ids) for u in units),
        },
    )
