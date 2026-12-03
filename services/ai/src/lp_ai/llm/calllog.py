"""`llm_calls` rows (DATABASE_SCHEMA §3.6): one per call, cache hits included, hashes only.

Written outside the stage's transaction on purpose: the log records what was spent even when the
stage later fails, which is when it is most useful.
"""

from typing import Any
from uuid import UUID

from psycopg_pool import AsyncConnectionPool

from lp_ai.llm.client import CallRecord


class DbCallLog:
    def __init__(
        self,
        pool: AsyncConnectionPool[Any],
        *,
        job_id: UUID | None,
        stage: str | None,
        provider: str,
    ) -> None:
        self.pool = pool
        self.job_id = job_id
        self.stage = stage
        self.provider = provider

    async def record(self, call: CallRecord) -> None:
        async with self.pool.connection() as conn:
            await conn.execute(
                """
                INSERT INTO llm_calls (job_id, stage, task, provider, model, prompt_version, cache_key,
                  cache_hit, input_tokens, output_tokens, latency_ms, validation_status,
                  repair_attempts, error, trace_id)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    self.job_id,
                    self.stage,
                    call.operation,
                    self.provider,
                    call.model,
                    call.prompt_version,
                    call.cache_key,
                    call.cache_hit,
                    call.input_tokens,
                    call.output_tokens,
                    call.latency_ms,
                    call.validation_status,
                    call.repair_attempts,
                    call.error,
                    call.trace_id,
                ),
            )
