"""`ai-worker` entrypoint: consumes BullMQ queues produced by the NestJS API (ADR-005).

Phase 1 serves only the cross-language queue spike (`lp-spike`). The pipeline queues (`lp-io`,
`lp-ml`) and their stage runner arrive in Phase 2 with the source job (docs/ROADMAP.md).
"""

import asyncio
import os
import signal

import structlog
from bullmq import Worker

from lp_ai.config import Settings, get_settings
from lp_ai.logs import configure_logging
from lp_ai.spikes.queue_spike import SPIKE_BINDING
from lp_ai.telemetry import configure_tracing
from lp_ai.worker.bindings import QueueBinding

log = structlog.get_logger("lp_ai.worker")

AVAILABLE: dict[str, QueueBinding] = {SPIKE_BINDING.queue: SPIKE_BINDING}


def build_bindings(enabled: set[str]) -> list[QueueBinding]:
    unknown = enabled - AVAILABLE.keys()
    if unknown:
        raise SystemExit(f"Unknown queue(s) in WORKER_QUEUES: {', '.join(sorted(unknown))}")
    return [AVAILABLE[name] for name in sorted(enabled)]


async def serve(settings: Settings, enabled: set[str]) -> None:
    redis_url = str(settings.redis_url)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)

    bindings = build_bindings(enabled)
    workers = [
        Worker(b.queue, b.handler, b.worker_opts(redis_url, settings.queue_prefix))
        for b in bindings
    ]
    log.info("worker.started", queues=[b.queue for b in bindings], pid=os.getpid())

    await stop.wait()
    log.info("worker.stopping", reason="signal")
    # Graceful: stop fetching new jobs and wait for in-flight jobs to finish.
    await asyncio.gather(*(w.close() for w in workers))
    log.info("worker.stopped")


def run() -> None:
    settings = get_settings()
    configure_logging(settings.log_level, json=settings.environment == "production")
    configure_tracing("lp-ai-worker", settings.otel_exporter_otlp_endpoint)
    raw = os.environ.get("WORKER_QUEUES", ",".join(AVAILABLE))
    enabled = {q.strip() for q in raw.split(",") if q.strip()}
    asyncio.run(serve(settings, enabled))


if __name__ == "__main__":
    run()
