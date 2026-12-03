"""Fixtures for integration tests: real Postgres (migrated), Redis and S3 storage.

Run with `uv run pytest -m integration` after `make infra && make migrate`. Rows are created the
way the NestJS API creates them (as the schema owner) and deleted after each test, so a running
dev API's reconciler never picks them up.
"""

import os
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import UUID

import numpy as np
import psycopg
import pytest
from psycopg_pool import AsyncConnectionPool
from redis.asyncio import Redis

from lp_ai.config import Settings, _repo_env_file
from lp_ai.contracts.pipeline import PIPELINES
from lp_ai.infra.events import EventPublisher
from lp_ai.infra.ids import uuid7
from lp_ai.infra.storage import Storage
from lp_ai.pipeline.runner import StageFn, StageRunner
from lp_ai.pipeline.subject import JobSubject

DEV_USER = UUID("00000000-0000-7000-8000-000000000001")
FIXTURES = Path(__file__).parent.parent / "fixtures" / "pdf"
#: Recorded Ollama responses for the LLM stages (extract, merge_in_book), so the whole source job
#: runs in CI without an inference server. Re-record with LP_RECORD_LLM=1 and Ollama running.
LLM_FIXTURE = Path(__file__).parent.parent / "fixtures" / "llm" / "source-pipeline.json"


def _owner_dsn() -> str:
    env_file = _repo_env_file()
    if env_file:
        for line in env_file.read_text().splitlines():
            if line.startswith("MIGRATION_DATABASE_URL="):
                os.environ.setdefault("MIGRATION_DATABASE_URL", line.split("=", 1)[1])
    return os.environ["MIGRATION_DATABASE_URL"]


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(  # type: ignore[call-arg]  # the rest comes from the env / repo .env
        work_dir=tmp_path / "work",
        stage_heartbeat_interval_s=0.2,
        queue_prefix="bull-pytest",
        parse_batch_pages=2,  # several batches even for a 3-page fixture
        analysis_unit_tokens=500,  # several extraction units even for 3 pages
        llm_backend="replay",
        llm_replay_fixture=LLM_FIXTURE,
        llm_record=os.environ.get("LP_RECORD_LLM") == "1",
        # A fresh cache per test: a hit from an earlier run would hide the replay path.
        llm_cache_prefix=f"llm-cache-pytest/{uuid7()}",
    )


@pytest.fixture
def owner() -> Iterator[psycopg.Connection[Any]]:
    with psycopg.connect(_owner_dsn(), autocommit=True) as conn:
        yield conn


class FakeJob:
    """The parts of a BullMQ job the runner reads."""

    def __init__(self, data: dict[str, Any], attempts_made: int = 0, attempts: int = 3) -> None:
        self.id = f"test-{uuid7()}"
        self.data = data
        self.attemptsMade = attempts_made
        self.opts = {"attempts": attempts}


class RecordingQueue:
    """Stands in for StageQueue: records what the runner enqueues instead of using Redis."""

    def __init__(self) -> None:
        self.enqueued: list[tuple[str, str, int]] = []

    async def enqueue(
        self, processing_job_id: str, subject: JobSubject, stage: str, run: int
    ) -> None:
        self.enqueued.append((processing_job_id, stage, run))

    async def close(self) -> None:
        return None


@dataclass
class Harness:
    runner: StageRunner
    queue: RecordingQueue
    storage: Storage
    owner: psycopg.Connection[Any]
    created_sources: list[UUID] = field(default_factory=list)

    def new_source(self, pdf_bytes: bytes, title: str = "Test book") -> tuple[UUID, UUID]:
        """A source with its file in storage and a queued source job, as the API creates them."""
        source_id, job_id = uuid7(), uuid7()
        key = f"users/{DEV_USER}/sources/{source_id}/original.pdf"
        self.storage.put_bytes(key, pdf_bytes, "application/pdf")
        self.owner.execute(
            """
            INSERT INTO users (id, email) VALUES (%s, 'dev@lp.local') ON CONFLICT (id) DO NOTHING
            """,
            (DEV_USER,),
        )
        self.owner.execute(
            """
            INSERT INTO sources (id, owner_id, title, format, status, original_filename, storage_key, size_bytes)
            VALUES (%s, %s, %s, 'pdf', 'processing', 'book.pdf', %s, %s)
            """,
            (source_id, DEV_USER, title, key, len(pdf_bytes)),
        )
        self.owner.execute(
            """
            INSERT INTO processing_jobs (id, job_type, source_id, requested_by, idempotency_key, pipeline_version, config)
            VALUES (%s, 'source', %s, %s, %s, 'test', '{}')
            """,
            (job_id, source_id, DEV_USER, f"test:{job_id}"),
        )
        for position, stage in enumerate(PIPELINES["source"]):
            self.owner.execute(
                "INSERT INTO processing_stages (id, job_id, stage, position) VALUES (%s, %s, %s, %s)",
                (uuid7(), job_id, stage.name, position),
            )
        self.created_sources.append(source_id)
        return source_id, job_id

    async def run_stage(
        self, job_id: UUID, source_id: UUID, stage: str, **kw: Any
    ) -> dict[str, Any]:
        data = {
            "schemaVersion": 1,
            "processingJobId": str(job_id),
            "jobType": "source",
            "sourceId": str(source_id),
            "stage": stage,
            "run": 1,
        }
        result: dict[str, Any] = await self.runner.handle(FakeJob(data, **kw), "token")
        return result

    async def run_all(self, job_id: UUID, source_id: UUID) -> None:
        for stage in PIPELINES["source"]:
            await self.run_stage(job_id, source_id, stage.name)


async def fake_embed(ctx: Any) -> Any:
    """Deterministic vectors instead of Ollama (CI has no inference server)."""
    from lp_ai.pipeline.context import StageOutcome
    from lp_ai.pipeline.stages.common import vector_literal

    async with ctx.db.connection() as conn:
        cur = await conn.execute("SELECT id FROM source_chunks WHERE job_id = %s", (ctx.job_id,))
        ids = [r[0] for r in await cur.fetchall()]
    rng = np.random.default_rng(7)
    vectors = [(vector_literal(rng.random(1024).tolist()), i) for i in ids]

    async def persist(conn: Any) -> None:
        async with conn.cursor() as c:
            await c.executemany(
                "UPDATE source_chunks SET embedding = %s::vector WHERE id = %s", vectors
            )

    return StageOutcome(persist=persist, metrics={"chunks": len(ids), "model": "fake"})


@pytest.fixture
async def harness(
    settings: Settings, owner: psycopg.Connection[Any], request: pytest.FixtureRequest
) -> AsyncIterator[Harness]:
    from lp_ai.pipeline.stages import STAGES

    stages: dict[str, StageFn] = dict(STAGES)
    if "ollama" not in request.keywords:
        stages["embed"] = fake_embed
    pool: AsyncConnectionPool[Any] = AsyncConnectionPool(
        str(settings.database_url), min_size=1, max_size=3, open=False
    )
    await pool.open()
    redis = Redis.from_url(str(settings.redis_url))
    storage = Storage(settings)
    queue = RecordingQueue()
    runner = StageRunner(
        settings=settings,
        pool=pool,
        storage=storage,
        events=EventPublisher(redis),
        queue=queue,
        stages=stages,
    )  # type: ignore[arg-type]
    h = Harness(runner=runner, queue=queue, storage=storage, owner=owner)
    try:
        yield h
    finally:
        if h.created_sources:
            owner.execute("DELETE FROM sources WHERE id = ANY(%s)", (h.created_sources,))
        await redis.aclose()
        await pool.close()
