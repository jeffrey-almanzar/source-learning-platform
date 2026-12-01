"""embed: Qwen3-Embedding vectors for retrieval chunks (ADR-008, ADR-020). The model is unloaded
at the end, so the next stage's model has the memory (ADR-008: one model at a time)."""

import time
from typing import Any

from psycopg import AsyncConnection

from lp_ai.llm.embeddings import Embedder
from lp_ai.llm.factory import build_backend
from lp_ai.pipeline.context import StageContext, StageOutcome
from lp_ai.pipeline.stages.common import vector_literal

BATCH = 32


async def run(ctx: StageContext) -> StageOutcome:
    async with ctx.db.connection() as conn:
        cur = await conn.execute(
            "SELECT id, text FROM source_chunks WHERE job_id = %s ORDER BY ordinal", (ctx.job_id,)
        )
        rows = await cur.fetchall()
    embedder = Embedder(build_backend(ctx.settings), ctx.settings.embedding_model, keep_alive="2m")
    started = time.monotonic()
    vectors: list[tuple[str, int]] = []
    try:
        for i in range(0, len(rows), BATCH):
            batch = rows[i : i + BATCH]
            vecs = await embedder.embed([text for _id, text in batch])
            vectors.extend(
                (vector_literal(v.tolist()), chunk_id)
                for (chunk_id, _t), v in zip(batch, vecs, strict=True)
            )
            ctx.checkpoint()
            await ctx.progress(100 * min(len(rows), i + BATCH) / max(1, len(rows)))
    finally:
        await embedder.unload()
    seconds = time.monotonic() - started

    async def persist(conn: AsyncConnection[Any]) -> None:
        async with conn.cursor() as cur:
            await cur.executemany(
                "UPDATE source_chunks SET embedding = %s::vector WHERE id = %s", vectors
            )

    return StageOutcome(
        persist=persist,
        metrics={
            "chunks": len(rows),
            "model": ctx.settings.embedding_model,
            "seconds": round(seconds, 1),
        },
    )
