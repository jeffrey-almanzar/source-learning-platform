"""Phase 3 failure scenarios on the extraction stages, against real Postgres and S3, with a
scripted model in place of Ollama: invalid JSON, citations outside the unit, Ollama going away
mid-stage (resume from the cache), and a redelivered stage."""

import json
import re
from typing import Any
from uuid import UUID

import numpy as np
import pytest

from lp_ai.llm.backend import ChatResponse, LLMUnavailable
from lp_ai.pipeline.stages import extract, merge_in_book
from tests.integration.conftest import FIXTURES, Harness

pytestmark = pytest.mark.integration

BOOK = (FIXTURES / "pom-strategic-planning-3p.pdf").read_bytes()
_BLOCK = re.compile(r"^\[(B\d+)\] (?:\(\w+\) )?(.*)$", re.MULTILINE)


class ScriptedBackend:
    """Answers extraction prompts with a claim copied from the passage's first paragraph, so it is
    supported by its citation. `script` overrides the first answers (e.g. broken JSON); `fail_on`
    makes the n-th extraction call raise as if Ollama had been restarted."""

    name = "scripted"

    def __init__(self, script: list[str] | None = None, fail_on: int | None = None) -> None:
        self.script = list(script or [])
        self.fail_on = fail_on
        self.extract_calls = 0

    async def chat(self, *, model: str, messages: list[dict[str, Any]], **_: Any) -> ChatResponse:
        system = messages[0]["content"]
        if "compare pairs" in system:
            return ChatResponse(json.dumps({"verdicts": []}), 10, 5, "stop")
        self.extract_calls += 1
        if self.fail_on == self.extract_calls:
            raise LLMUnavailable("Ollama /api/chat failed after 4 tries: connection refused")
        if self.script:
            return ChatResponse(self.script.pop(0), 100, 50, "stop")
        blocks = [
            (bid, text)
            for bid, text in _BLOCK.findall(messages[1]["content"])
            if len(text.split()) > 12
        ]
        bid, text = blocks[0]
        name = f"strategic idea {bid}"
        answer = {
            "concepts": [
                {
                    "name": name,
                    "aliases": [],
                    "kind": "concept",
                    "definition": {"text": text, "block_ids": [bid]},
                    "introduced_here": True,
                    "depends_on": [],
                }
            ],
            "claims": [
                {
                    "text": " ".join(text.split()[:20]),
                    "block_ids": [bid],
                    "concepts": [name],
                    "type": "principle",
                    "conditions": None,
                    "stance": "stated",
                }
            ],
        }
        return ChatResponse(json.dumps(answer), 100, 50, "stop")

    async def embed(
        self, *, model: str, texts: list[str], keep_alive: str | int
    ) -> list[list[float]]:
        # The same direction for every text: cosine 1, so support is decided by word overlap.
        return [list(np.ones(1024, dtype=float)) for _ in texts]

    async def unload(self, model: str) -> None:
        return None


def use(monkeypatch: pytest.MonkeyPatch, backend: ScriptedBackend) -> None:
    monkeypatch.setattr(extract, "build_backend", lambda _s: backend)
    monkeypatch.setattr(merge_in_book, "build_backend", lambda _s: backend)


async def until_extract(harness: Harness) -> tuple[UUID, UUID]:
    source_id, job_id = harness.new_source(BOOK)
    for stage in ("probe", "parse", "segment", "embed"):
        await harness.run_stage(job_id, source_id, stage)
    return source_id, job_id


def scalar(harness: Harness, sql: str, *params: object) -> Any:
    row = harness.owner.execute(sql, params).fetchone()
    return row[0] if row else None


async def test_ollama_restart_mid_extract_resumes_from_the_cache(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    source_id, job_id = await until_extract(harness)
    flaky = ScriptedBackend(fail_on=2)
    use(monkeypatch, flaky)
    with pytest.raises(LLMUnavailable):
        await harness.run_stage(job_id, source_id, "extract")
    stage = harness.owner.execute(
        "SELECT status::text, error_code FROM processing_stages WHERE job_id = %s AND stage = 'extract'",
        (job_id,),
    ).fetchone()
    assert stage is not None and stage[1] == "MODEL_UNAVAILABLE"
    assert scalar(harness, "SELECT count(*) FROM claims WHERE job_id = %s", job_id) == 0

    # BullMQ redelivers (attempt 2) once Ollama is back: unit 1 comes from the cache.
    healthy = ScriptedBackend()
    use(monkeypatch, healthy)
    await harness.run_stage(job_id, source_id, "extract", attempts_made=1)
    hits = scalar(
        harness,
        "SELECT count(*) FROM llm_calls WHERE job_id = %s AND stage = 'extract' AND cache_hit",
        job_id,
    )
    units = scalar(
        harness,
        "SELECT (metrics->'unit_status'->>'cached')::int FROM processing_stages WHERE job_id = %s AND stage = 'extract'",
        job_id,
    )
    assert hits == units == 1
    assert scalar(harness, "SELECT count(*) FROM claims WHERE job_id = %s", job_id) >= 2


async def test_invalid_json_and_foreign_citations_are_repaired_or_salvaged(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    source_id, job_id = await until_extract(harness)
    first_block = scalar(
        harness,
        "SELECT ordinal FROM source_blocks WHERE job_id = %s AND kind = 'paragraph' ORDER BY ordinal LIMIT 1",
        job_id,
    )
    foreign = json.dumps(
        {
            "concepts": [],
            "claims": [
                {
                    "text": "A claim citing a block of another unit and a block that exists nowhere.",
                    "block_ids": ["B99999"],
                    "concepts": ["nowhere"],
                    "type": "principle",
                    "conditions": None,
                    "stance": "stated",
                }
            ],
        }
    )
    # Unit 1: broken JSON, then two answers citing only a block outside the unit -> no valid
    # citation after the repair budget: the claim is dropped, the unit counts as salvaged.
    backend = ScriptedBackend(script=["{not json", foreign, foreign])
    use(monkeypatch, backend)
    await harness.run_stage(job_id, source_id, "extract")
    metrics = scalar(
        harness,
        "SELECT metrics FROM processing_stages WHERE job_id = %s AND stage = 'extract'",
        job_id,
    )
    assert metrics["unit_status"].get("salvaged") == 1
    assert metrics["dropped"]["no_valid_citation"] >= 1
    assert metrics["llm"]["failed"] == 1
    statuses = [
        r[0]
        for r in harness.owner.execute(
            "SELECT validation_status FROM llm_calls WHERE job_id = %s AND stage = 'extract' ORDER BY id",
            (job_id,),
        )
    ]
    assert statuses[0] == "failed" and set(statuses[1:]) <= {"valid"}
    # Nothing cites B99999, and every claim cites a block of this job.
    assert first_block is not None
    assert (
        scalar(
            harness,
            """
            SELECT count(*) FROM claims c WHERE c.job_id = %s AND NOT EXISTS (
              SELECT 1 FROM claim_evidence e JOIN source_blocks b ON b.id = e.block_id
               WHERE e.claim_id = c.id AND b.job_id = c.job_id)
            """,
            job_id,
        )
        == 0
    )

    # The rest of the job completes; redelivering merge_in_book changes nothing.
    await harness.run_stage(job_id, source_id, "merge_in_book")
    concepts = scalar(harness, "SELECT count(*) FROM book_concepts WHERE job_id = %s", job_id)
    assert concepts >= 1
    assert await harness.run_stage(job_id, source_id, "merge_in_book") == {
        "skipped": "already done"
    }
    await harness.run_stage(job_id, source_id, "finalize_source")
    assert scalar(harness, "SELECT status::text FROM sources WHERE id = %s", source_id) == "ready"
