"""What a stage function receives, and what it returns."""

import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import UUID

from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool

from lp_ai.config import Settings
from lp_ai.contracts.progress_event import Type
from lp_ai.infra.events import EventPublisher
from lp_ai.infra.storage import Storage
from lp_ai.pipeline.errors import SOURCE_MISSING, PipelineError, StageCancelled
from lp_ai.pipeline.repository import SourceInfo
from lp_ai.pipeline.subject import JobSubject

Persist = Callable[[AsyncConnection[Any]], Awaitable[None]]


@dataclass(slots=True)
class StageContext:
    job_id: UUID
    stage: str
    run: int
    attempt: int
    subject: JobSubject
    source_info: SourceInfo | None
    settings: Settings
    storage: Storage
    events: EventPublisher
    #: Per-job scratch directory, shared by stages on the same host (a cache, never the truth).
    workdir: Path
    #: For reading earlier stages' results. A stage's own results are written only by
    #: `StageOutcome.persist`, inside the transaction that marks the stage succeeded.
    db: AsyncConnectionPool[Any]
    cancel_requested: bool = False
    #: Latest progress (0-100); the heartbeat stores it so GET …/status shows it too.
    current_progress: int = 0
    _last_progress: float = field(default=0.0, repr=False)

    @property
    def source(self) -> SourceInfo:
        if self.source_info is None:
            raise PipelineError(SOURCE_MISSING, f"stage {self.stage} needs a source job")
        return self.source_info

    def checkpoint(self) -> None:
        """Cooperative cancellation point: call between units of work."""
        if self.cancel_requested:
            raise StageCancelled()

    async def progress(self, percent: float) -> None:
        """Publishes progress, throttled to one event per second (except completion)."""
        pct = max(0, min(100, int(percent)))
        self.current_progress = pct
        now = time.monotonic()
        if pct < 100 and now - self._last_progress < 1.0:
            return
        self._last_progress = now
        await self.events.publish(
            Type.stage_progress,
            subject=self.subject,
            job_id=self.job_id,
            stage=self.stage,
            progress=pct,
        )

    def output_prefix(self, stage: str | None = None) -> str:
        """Deterministic storage prefix for a stage's artifacts (reruns overwrite). Lives under
        the owner's prefix so deleting a user's data is one prefix (ARCHITECTURE §9.1)."""
        name = stage or self.stage
        if self.source_info:
            return f"users/{self.source_info.owner_id}/sources/{self.source_info.id}/jobs/{self.job_id}/{name}"
        return f"jobs/{self.job_id}/{name}"


async def _noop(_: AsyncConnection[Any]) -> None:
    return None


@dataclass(slots=True)
class StageOutcome:
    #: Writes the stage's results. Runs in the same transaction that marks the stage succeeded.
    persist: Persist = _noop
    metrics: dict[str, Any] = field(default_factory=dict)
    skipped: bool = False
    #: Best-effort work after commit (e.g. deleting scratch files).
    after_commit: Callable[[], None] | None = None
