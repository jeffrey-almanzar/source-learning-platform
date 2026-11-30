"""`ai-worker` entrypoint: consumes BullMQ queues produced by the NestJS API (ADR-005).

Queues are resource classes (packages/contracts/pipeline.json): `lp-io` for deterministic stages,
`lp-ml` for stages that load a model. `lp-ml` runs one job at a time locally so layout, OCR,
embedding and language models are never in memory together (ADR-008, measured in Phase 1).
"""

import asyncio
import os
import signal

import structlog
from bullmq import Worker
from psycopg_pool import AsyncConnectionPool
from redis.asyncio import Redis

from lp_ai.config import Settings, get_settings
from lp_ai.contracts.pipeline import PIPELINE_QUEUES
from lp_ai.infra.events import EventPublisher
from lp_ai.infra.queue import StageQueue
from lp_ai.infra.storage import Storage
from lp_ai.logs import configure_logging
from lp_ai.pipeline.runner import StageRunner
from lp_ai.pipeline.stages import STAGES
from lp_ai.spikes.queue_spike import SPIKE_BINDING
from lp_ai.telemetry import configure_tracing
from lp_ai.worker.bindings import QueueBinding

log = structlog.get_logger("lp_ai.worker")


def build_bindings(
    enabled: set[str], runner: StageRunner, settings: Settings
) -> list[QueueBinding]:
    available: dict[str, QueueBinding] = {
        q: QueueBinding(
            queue=q,
            handler=runner.handle,
            concurrency=settings.ml_worker_concurrency
            if q == "lp-ml"
            else settings.io_worker_concurrency,
            # Long stages renew the lock every 15 s; a crashed worker's job is redelivered within
            # about a minute (lock expiry + stalled check).
            lock_duration_ms=30_000,
            stalled_interval_ms=30_000,
            max_stalled_count=2,
        )
        for q in PIPELINE_QUEUES
    }
    available[SPIKE_BINDING.queue] = SPIKE_BINDING
    unknown = enabled - available.keys()
    if unknown:
        raise SystemExit(f"Unknown queue(s) in WORKER_QUEUES: {', '.join(sorted(unknown))}")
    return [available[name] for name in sorted(enabled)]


async def serve(settings: Settings, enabled: set[str]) -> None:
    redis_url = str(settings.redis_url)
    pool: AsyncConnectionPool = AsyncConnectionPool(
        str(settings.database_url),
        min_size=1,
        max_size=5,
        open=False,
        kwargs={"application_name": "lp-ai-worker"},
    )
    await pool.open(wait=True, timeout=10)
    redis = Redis.from_url(redis_url)
    queue = StageQueue(redis_url, settings.queue_prefix)
    runner = StageRunner(
        settings=settings,
        pool=pool,
        storage=Storage(settings),
        events=EventPublisher(redis),
        queue=queue,
        stages=STAGES,
    )

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)

    bindings = build_bindings(enabled, runner, settings)
    workers = [
        Worker(b.queue, b.handler, b.worker_opts(redis_url, settings.queue_prefix))
        for b in bindings
    ]
    log.info("worker.started", queues=[b.queue for b in bindings], pid=os.getpid())

    await stop.wait()
    log.info("worker.stopping", reason="signal")
    # Graceful: stop fetching new jobs and wait for in-flight jobs to finish.
    await asyncio.gather(*(w.close() for w in workers))
    await queue.close()
    await redis.aclose()
    await pool.close()
    log.info("worker.stopped")


def run() -> None:
    settings = get_settings()
    configure_logging(settings.log_level, json=settings.environment == "production")
    configure_tracing("lp-ai-worker", settings.otel_exporter_otlp_endpoint)
    raw = os.environ.get("WORKER_QUEUES", ",".join(PIPELINE_QUEUES))
    enabled = {q.strip() for q in raw.split(",") if q.strip()}
    asyncio.run(serve(settings, enabled))


if __name__ == "__main__":
    run()
