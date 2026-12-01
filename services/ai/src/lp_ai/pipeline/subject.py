"""What a job is about: a source, a space, or a lesson in a space (ARCHITECTURE §6.1)."""

from dataclasses import dataclass
from typing import Any
from uuid import UUID

from lp_ai.contracts.stage_job import JobType


@dataclass(frozen=True, slots=True)
class JobSubject:
    job_type: JobType
    source_id: UUID | None = None
    space_id: UUID | None = None
    lesson_id: UUID | None = None

    def channels(self) -> list[str]:
        """Redis pub/sub channels for progress events (the API relays them over SSE)."""
        if self.job_type == JobType.source:
            return [f"source:{self.source_id}:events"]
        return [f"space:{self.space_id}:events"]

    def payload_fields(self) -> dict[str, Any]:
        """The subject part of a stage-job payload or progress event (camelCase aliases)."""
        out: dict[str, Any] = {"jobType": self.job_type.value}
        if self.source_id:
            out["sourceId"] = str(self.source_id)
        if self.space_id:
            out["spaceId"] = str(self.space_id)
        if self.lesson_id:
            out["lessonId"] = str(self.lesson_id)
        return out
