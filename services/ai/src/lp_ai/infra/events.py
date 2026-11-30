"""Best-effort progress events to Redis pub/sub (Postgres remains the source of truth)."""

from datetime import UTC, datetime
from uuid import UUID

import structlog
from redis.asyncio import Redis

from lp_ai.contracts.progress_event import ProgressEvent, Type
from lp_ai.pipeline.subject import JobSubject

log = structlog.get_logger("lp_ai.events")


class EventPublisher:
    def __init__(self, redis: Redis) -> None:
        self._redis = redis

    async def publish(
        self,
        type_: Type,
        *,
        subject: JobSubject,
        job_id: UUID,
        stage: str | None = None,
        progress: int | None = None,
        error_code: str | None = None,
        message: str | None = None,
    ) -> None:
        event = ProgressEvent.model_validate(
            {
                "schemaVersion": 1,
                "type": type_,
                **subject.payload_fields(),
                "processingJobId": job_id,
                "stage": stage,
                "progress": progress,
                "errorCode": error_code,
                "message": message,
                "at": datetime.now(UTC),
            }
        )
        data = event.model_dump_json(by_alias=True, exclude_none=True)
        try:
            for channel in subject.channels():
                await self._redis.publish(channel, data)
        except Exception as exc:  # never fail a stage because a progress event was lost
            log.warning("events.publish_failed", error=str(exc), type=type_.value)
