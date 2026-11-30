"""BullMQ producer used by workers to enqueue the next stage (ADR-005)."""

from typing import Any

from bullmq import Queue

from lp_ai.contracts.pipeline import PIPELINES, PipelineStage
from lp_ai.contracts.stage_job import StageJobPayload
from lp_ai.pipeline.subject import JobSubject

_DAY_S = 24 * 60 * 60


def bull_job_id(processing_job_id: str, stage: str, run: int) -> str:
    """Must match `bullJobId` in the API (apps/api/src/processing/domain/pipeline.ts)."""
    return f"{processing_job_id}.{stage}.r{run}"


def stage_definition(job_type: str, stage: str) -> PipelineStage:
    for s in PIPELINES[job_type]:
        if s.name == stage:
            return s
    raise ValueError(f"stage {stage!r} is not part of the {job_type} pipeline")


def next_stage(job_type: str, stage: str) -> PipelineStage | None:
    stages = PIPELINES[job_type]
    names = [s.name for s in stages]
    i = names.index(stage)
    return stages[i + 1] if i + 1 < len(stages) else None


class StageQueue:
    def __init__(self, redis_url: str, prefix: str = "bull") -> None:
        self._redis_url = redis_url
        self._prefix = prefix
        self._queues: dict[str, Queue] = {}

    def _queue(self, name: str) -> Queue:
        if name not in self._queues:
            self._queues[name] = Queue(
                name, {"connection": self._redis_url, "prefix": self._prefix}
            )
        return self._queues[name]

    async def enqueue(
        self, processing_job_id: str, subject: JobSubject, stage: str, run: int
    ) -> None:
        """Idempotent: re-adding the same deterministic jobId is a no-op in BullMQ."""
        definition = stage_definition(subject.job_type.value, stage)
        payload = StageJobPayload.model_validate(
            {
                "schemaVersion": 1,
                "processingJobId": processing_job_id,
                **subject.payload_fields(),
                "stage": stage,
                "run": run,
            }
        )
        opts: dict[str, Any] = {
            "jobId": bull_job_id(processing_job_id, stage, run),
            "attempts": definition.attempts,
            "backoff": {"type": "exponential", "delay": definition.backoff_ms},
            "removeOnComplete": {"age": 7 * _DAY_S},
            "removeOnFail": {"age": 30 * _DAY_S},
        }
        await self._queue(definition.queue).add(
            stage, payload.model_dump(mode="json", by_alias=True, exclude_none=True), opts
        )

    async def close(self) -> None:
        for q in self._queues.values():
            await q.close()
