"""The whole source job against real Postgres and S3: probe → parse (Docling) → segment → embed →
extract → merge_in_book → finalize_source, on a 3-page excerpt of an open textbook. The LLM stages
replay recorded Ollama responses (tests/fixtures/llm). Phase 2 and 3 exit criteria in miniature."""

import json
from pathlib import Path
from typing import Any

import psycopg
import pytest

from lp_ai.parsing.pdf import inspect_pdf
from lp_ai.parsing.pipeline import parse_book
from tests.integration.conftest import FIXTURES, Harness

pytestmark = pytest.mark.integration

BOOK = (FIXTURES / "pom-strategic-planning-3p.pdf").read_bytes()


def one(owner: psycopg.Connection[Any], sql: str, *params: object) -> Any:
    row = owner.execute(sql, params).fetchone()
    return row[0] if row else None


async def test_source_job_end_to_end(harness: Harness) -> None:
    source_id, job_id = harness.new_source(BOOK)
    await harness.run_all(job_id, source_id)
    owner = harness.owner

    assert one(owner, "SELECT status FROM processing_jobs WHERE id = %s", job_id) == "succeeded"
    assert one(owner, "SELECT status FROM sources WHERE id = %s", source_id) == "ready"
    assert one(owner, "SELECT active_job_id FROM sources WHERE id = %s", source_id) == job_id
    assert one(owner, "SELECT page_count FROM sources WHERE id = %s", source_id) == 3

    # Hard gate: every block has a page and a box inside the page (finalize enforces it too).
    blocks = owner.execute(
        "SELECT ordinal, kind::text, text, page_start, page_end, bboxes FROM source_blocks WHERE job_id = %s ORDER BY ordinal",
        (job_id,),
    ).fetchall()
    assert len(blocks) > 20
    assert all(b[5] and all(0 <= box["page"] <= 2 for box in b[5]) for b in blocks)
    texts = " ".join(b[2] for b in blocks)
    assert "Step Four: Establish Objectives and Goals" in texts
    # The running header ("2.1 • Developing a Strategic Plan 53") is furniture, not body text.
    assert not any(
        "Developing a Strategic Plan" in b[2] and b[2].rstrip().endswith(("51", "52", "53"))
        for b in blocks
    )
    # The paragraph that continues from page 0 to page 1 is one block with a box on each page.
    assert any(b[3] == 0 and b[4] == 1 and len(b[5]) == 2 for b in blocks)

    # Retrieval chunks map to real blocks and are embedded.
    chunks = one(
        owner,
        "SELECT count(*) FROM source_chunks WHERE job_id = %s AND embedding IS NOT NULL",
        job_id,
    )
    assert chunks >= 2
    # Each stage handed off to the next one, in order.
    assert [s for _j, s, _r in harness.queue.enqueued] == [
        "parse",
        "segment",
        "embed",
        "extract",
        "merge_in_book",
        "finalize_source",
    ]

    # Phase 3: cited claims (hard gate: each has evidence in its own version) and book concepts.
    claims = one(owner, "SELECT count(*) FROM claims WHERE job_id = %s", job_id)
    assert claims >= 5
    assert (
        one(
            owner,
            """
            SELECT count(*) FROM claims c WHERE c.job_id = %s AND NOT EXISTS (
              SELECT 1 FROM claim_evidence e JOIN source_blocks b ON b.id = e.block_id
               WHERE e.claim_id = c.id AND b.job_id = c.job_id)
            """,
            job_id,
        )
        == 0
    )
    assert (
        one(owner, "SELECT count(*) FROM claims WHERE job_id = %s AND embedding IS NULL", job_id)
        == 0
    )
    concepts = one(owner, "SELECT count(*) FROM book_concepts WHERE job_id = %s", job_id)
    assert concepts >= 3
    assert (
        one(
            owner,
            "SELECT count(*) FROM book_concept_claims l JOIN book_concepts k ON k.id = l.book_concept_id WHERE k.job_id = %s",
            job_id,
        )
        >= 3
    )
    # Every model call is logged (hashes only), per stage.
    stages = {
        r[0]
        for r in owner.execute("SELECT DISTINCT stage FROM llm_calls WHERE job_id = %s", (job_id,))
    }
    assert "extract" in stages

    # Analysis units for Phase 3 were stored as an artifact.
    prefix = one(
        owner,
        "SELECT output_prefix FROM processing_stages WHERE job_id = %s AND stage = 'segment'",
        job_id,
    )
    units = json.loads(harness.storage.get_bytes(f"{prefix}/units.json") or b"[]")
    assert units and all(u["block_ids"] for u in units)


async def test_redelivered_stage_is_a_noop(harness: Harness) -> None:
    source_id, job_id = harness.new_source(BOOK)
    await harness.run_stage(job_id, source_id, "probe")
    await harness.run_stage(job_id, source_id, "parse")
    before = one(harness.owner, "SELECT count(*) FROM source_blocks WHERE job_id = %s", job_id)
    again = await harness.run_stage(job_id, source_id, "parse")  # BullMQ redelivery after a crash
    assert again == {"skipped": "already done"}
    assert (
        one(harness.owner, "SELECT count(*) FROM source_blocks WHERE job_id = %s", job_id) == before
    )


async def test_corrupt_file_fails_the_job_permanently(harness: Harness) -> None:
    from bullmq import UnrecoverableError

    source_id, job_id = harness.new_source(b"%PDF-1.7\n" + b"\x00garbage" * 2000)
    with pytest.raises(UnrecoverableError, match="SOURCE_CORRUPT"):
        await harness.run_stage(job_id, source_id, "probe")
    assert (
        one(harness.owner, "SELECT status FROM processing_jobs WHERE id = %s", job_id) == "failed"
    )
    assert (
        one(harness.owner, "SELECT error_code FROM processing_jobs WHERE id = %s", job_id)
        == "SOURCE_CORRUPT"
    )
    assert one(harness.owner, "SELECT status FROM sources WHERE id = %s", source_id) == "failed"


async def test_parse_resumes_from_batch_checkpoints(tmp_path: Path) -> None:
    """A crash mid-parse loses at most one batch: finished batches are reused, not re-parsed."""
    from lp_ai.parsing.docling_parser import DoclingParser
    from lp_ai.parsing.ocr import RapidOcrFallback

    pdf = tmp_path / "book.pdf"
    pdf.write_bytes(BOOK)
    facts = inspect_pdf(pdf)
    first = await parse_book(
        pdf,
        facts,
        parser_factory=DoclingParser,
        ocr_factory=RapidOcrFallback,
        checkpoint_dir=tmp_path / "ck",
        batch_pages=1,
    )

    def no_parser() -> Any:
        raise AssertionError("every batch is checkpointed: the parser must not load again")

    second = await parse_book(
        pdf,
        facts,
        parser_factory=no_parser,
        ocr_factory=RapidOcrFallback,
        checkpoint_dir=tmp_path / "ck",
        batch_pages=1,
    )
    assert second.metrics["batches_reused"] == 3
    assert [b.text for b in second.blocks] == [b.text for b in first.blocks]


async def test_image_only_page_is_read_by_ocr(tmp_path: Path) -> None:
    """A page with no text layer (a scan, a photo of notes) still yields cited text (ADR-011)."""
    import pypdfium2 as pdfium

    from lp_ai.parsing.docling_parser import DoclingParser
    from lp_ai.parsing.ocr import RapidOcrFallback

    image = (
        pdfium.PdfDocument(FIXTURES / "pom-strategic-planning-3p.pdf")[1]
        .render(scale=200 / 72)
        .to_pil()
        .convert("RGB")
    )
    pdf = tmp_path / "scan.pdf"
    image.save(pdf, resolution=200)
    facts = inspect_pdf(pdf)
    assert facts.text_layer_pages == 0
    result = await parse_book(
        pdf,
        facts,
        parser_factory=DoclingParser,
        ocr_factory=RapidOcrFallback,
        checkpoint_dir=tmp_path / "ck",
    )
    text = " ".join(b.text for b in result.blocks)
    assert "Objectives and Goals" in text
    assert all(b.ocr for b in result.blocks)
    # The fallback engine on its own, too: plain floats, boxes on the page.
    items = RapidOcrFallback().page_items(pdf, 0)
    assert items and all(isinstance(i.bbox.x0, float) for i in items if i.bbox)
    json.dumps([i.bbox.as_json() for i in items if i.bbox])


@pytest.mark.ollama
async def test_end_to_end_with_real_embeddings(harness: Harness) -> None:
    source_id, job_id = harness.new_source(BOOK)
    await harness.run_all(job_id, source_id)
    dims = one(
        harness.owner,
        "SELECT vector_dims(embedding) FROM source_chunks WHERE job_id = %s LIMIT 1",
        job_id,
    )
    assert dims == 1024
