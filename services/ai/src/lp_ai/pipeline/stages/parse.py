"""parse: layout-aware parsing (Docling, ADR-010), OCR (ADR-011) and normalisation into blocks
and sections (ARCHITECTURE §5.2-5.4). Page batches are checkpointed in the scratch directory."""

import json
from collections import defaultdict
from dataclasses import asdict
from typing import Any

from psycopg import AsyncConnection
from psycopg.types.json import Jsonb

from lp_ai.infra.ids import uuid7
from lp_ai.parsing.docling_parser import DoclingParser
from lp_ai.parsing.ocr import RapidOcrFallback
from lp_ai.parsing.pdf import inspect_pdf
from lp_ai.parsing.pipeline import parse_book
from lp_ai.pipeline.context import StageContext, StageOutcome
from lp_ai.pipeline.stages.common import ensure_pdf
from lp_ai.worker.blocking import run_blocking


async def run(ctx: StageContext) -> StageOutcome:
    pdf = await ensure_pdf(ctx)
    facts = await run_blocking(inspect_pdf, pdf)
    result = await parse_book(
        pdf,
        facts,
        parser_factory=DoclingParser,
        ocr_factory=RapidOcrFallback,
        checkpoint_dir=ctx.workdir / "parse-batches",
        batch_pages=ctx.settings.parse_batch_pages,
        progress=ctx.progress,
        checkpoint=ctx.checkpoint,
        reocr_parser_factory=lambda: DoclingParser(full_page_ocr=True),
    )
    # Our normalised output, kept for debugging and re-normalising without re-parsing.
    artifact = json.dumps(
        {
            "blocks": [asdict(b) for b in result.blocks],
            "sections": [asdict(s) for s in result.sections],
            "metrics": result.metrics,
        },
        ensure_ascii=False,
    ).encode()
    await run_blocking(
        ctx.storage.put_bytes,
        f"{ctx.output_prefix()}/normalized.json",
        artifact,
        "application/json",
    )

    ocr_pages: dict[int, list[float]] = defaultdict(list)
    for b in result.blocks:
        if b.ocr:
            for box in b.bboxes:
                ocr_pages[box.page].append(b.ocr_confidence or 0.0)

    async def persist(conn: AsyncConnection[Any]) -> None:
        # Delete-then-insert inside the commit transaction: a rerun converges to the same rows.
        await conn.execute("DELETE FROM source_index_terms WHERE job_id = %s", (ctx.job_id,))
        await conn.execute("DELETE FROM source_chunks WHERE job_id = %s", (ctx.job_id,))
        await conn.execute("DELETE FROM source_blocks WHERE job_id = %s", (ctx.job_id,))
        await conn.execute("DELETE FROM source_sections WHERE job_id = %s", (ctx.job_id,))
        section_ids = [uuid7() for _ in result.sections]
        async with conn.cursor() as cur:
            await cur.executemany(
                """
                INSERT INTO source_sections (id, job_id, source_id, parent_id, ordinal, level, title, path, role, page_start, page_end)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                [
                    (
                        section_ids[s.ordinal],
                        ctx.job_id,
                        ctx.source.id,
                        section_ids[s.parent] if s.parent is not None else None,
                        s.ordinal,
                        s.level,
                        s.title[:500],
                        [p[:500] for p in s.path],
                        s.role,
                        s.page_start,
                        s.page_end,
                    )
                    for s in result.sections
                ],
            )
            # COPY: a 600-page book has tens of thousands of blocks; one round trip.
            async with cur.copy(
                """COPY source_blocks (job_id, source_id, section_id, ordinal, kind, text, page_start, page_end,
                                       page_label, bboxes, token_count, ocr, ocr_confidence)
                   FROM STDIN"""
            ) as copy:
                for b in result.blocks:
                    await copy.write_row(
                        (
                            ctx.job_id,
                            ctx.source.id,
                            section_ids[b.section],
                            b.ordinal,
                            b.kind,
                            b.text,
                            b.page_start,
                            b.page_end,
                            b.page_label,
                            Jsonb([box.as_json() for box in b.bboxes]),
                            b.token_count,
                            b.ocr,
                            b.ocr_confidence,
                        )
                    )
            # Footnote links refer to other blocks of this job, known only after insert.
            links = [
                (ctx.job_id, b.footnote_of, ctx.job_id, b.ordinal)
                for b in result.blocks
                if b.footnote_of is not None
            ]
            if links:
                await cur.executemany(
                    """
                    UPDATE source_blocks SET footnote_of = (SELECT id FROM source_blocks WHERE job_id = %s AND ordinal = %s)
                     WHERE job_id = %s AND ordinal = %s
                    """,
                    links,
                )
            if result.index_terms:
                await cur.executemany(
                    "INSERT INTO source_index_terms (job_id, term, page_labels) VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
                    [
                        (ctx.job_id, term[:300], refs[:200])
                        for term, refs in result.index_terms.items()
                    ],
                )
            await cur.executemany(
                "UPDATE source_pages SET page_label = COALESCE(page_label, %s) WHERE job_id = %s AND page_index = %s",
                [(label, ctx.job_id, page) for page, label in result.page_labels.items()],
            )
            if ocr_pages:
                await cur.executemany(
                    "UPDATE source_pages SET ocr_used = true, ocr_confidence = %s WHERE job_id = %s AND page_index = %s",
                    [
                        (round(sum(v) / len(v), 3), ctx.job_id, page)
                        for page, v in ocr_pages.items()
                    ],
                )

    return StageOutcome(persist=persist, metrics=dict(result.metrics))
