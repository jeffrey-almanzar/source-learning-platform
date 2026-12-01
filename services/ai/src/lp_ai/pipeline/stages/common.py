"""Helpers shared by source-job stages."""

from pathlib import Path

from lp_ai.pipeline.context import StageContext
from lp_ai.pipeline.errors import SOURCE_MISSING, PipelineError
from lp_ai.worker.blocking import run_blocking


async def ensure_pdf(ctx: StageContext) -> Path:
    """The source PDF in the job's scratch directory (downloaded once per host)."""
    if not ctx.source.storage_key:
        raise PipelineError(SOURCE_MISSING, "source has no stored file")
    path = ctx.workdir / "source.pdf"
    if not path.exists():
        await run_blocking(ctx.storage.download, ctx.source.storage_key, path)
    return path


def vector_literal(values: list[float]) -> str:
    """pgvector's text input format, so no client-side adapter is needed."""
    return "[" + ",".join(f"{v:.6f}" for v in values) + "]"
