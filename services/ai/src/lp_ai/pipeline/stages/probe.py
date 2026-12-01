"""probe: is this a readable PDF we may process? Pages, sizes, labels, text layer, outline,
metadata, checksum (ARCHITECTURE §5.1). No ML: fails fast before any model loads."""

from typing import Any

from psycopg import AsyncConnection, errors
from psycopg.types.json import Jsonb

from lp_ai.parsing.pdf import inspect_pdf
from lp_ai.pipeline.context import StageContext, StageOutcome
from lp_ai.pipeline.errors import CHECKSUM_CONFLICT, SOURCE_MISSING, SOURCE_TOO_LARGE, PipelineError
from lp_ai.worker.blocking import run_blocking


async def run(ctx: StageContext) -> StageOutcome:
    if not ctx.source.storage_key:
        raise PipelineError(SOURCE_MISSING, "source has no stored file")
    path = ctx.workdir / "source.pdf"
    size, digest = await run_blocking(
        ctx.storage.download_with_sha256, ctx.source.storage_key, path
    )
    facts = await run_blocking(inspect_pdf, path)
    if facts.page_count > ctx.settings.max_pages:
        raise PipelineError(
            SOURCE_TOO_LARGE,
            f"the PDF has {facts.page_count} pages; the limit is {ctx.settings.max_pages}",
        )
    checksum_changed = ctx.source.checksum_sha256 != digest
    metadata: dict[str, Any] = {
        **facts.metadata,
        "outlineEntries": len(facts.outline),
        "textLayerPages": facts.text_layer_pages,
    }

    async def persist(conn: AsyncConnection[Any]) -> None:
        await conn.execute("DELETE FROM source_pages WHERE job_id = %s", (ctx.job_id,))
        async with conn.cursor() as cur:
            await cur.executemany(
                """
                INSERT INTO source_pages (job_id, page_index, page_label, width_pt, height_pt, has_text_layer)
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                [
                    (ctx.job_id, p.index, p.label, p.width, p.height, p.has_text_layer)
                    for p in facts.pages
                ],
            )
        try:
            await conn.execute(
                """
                UPDATE sources SET page_count = %s, pdf_metadata = %s, language = 'en',
                       checksum_sha256 = %s, updated_at = now()
                 WHERE id = %s
                """,
                (facts.page_count, Jsonb(metadata), digest, ctx.source.id),
            )
        except errors.UniqueViolation as exc:
            # The declared checksum was wrong and the real bytes match another of the user's
            # sources: processing it would duplicate that one (ADR-023).
            raise PipelineError(
                CHECKSUM_CONFLICT, "this file is identical to another source you already uploaded"
            ) from exc

    return StageOutcome(
        persist=persist,
        metrics={
            "bytes": size,
            "pages": facts.page_count,
            "text_layer_pages": facts.text_layer_pages,
            "scanned_share": round(1 - facts.text_layer_pages / max(1, facts.page_count), 3),
            "outline_entries": len(facts.outline),
            "checksum_corrected": checksum_changed,
        },
    )
