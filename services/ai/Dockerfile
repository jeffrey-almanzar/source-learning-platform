# syntax=docker/dockerfile:1
# CPU image for CI and Linux environments. Locally on macOS, run the service natively instead
# (Docker has no Metal GPU access, ADR-004). PyTorch comes from its CPU wheel index on Linux
# (pyproject.toml); a CUDA variant is a separate build when a GPU host is used.
FROM python:3.12-slim AS base
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never PYTHONUNBUFFERED=1
# Shared libraries OpenCV needs inside Docling and RapidOCR (layout and OCR image handling).
RUN apt-get update \
 && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /app

COPY pyproject.toml uv.lock .python-version ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --no-install-project
COPY src ./src
COPY README.md ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev

RUN useradd --create-home --uid 10001 app
USER app
ENV PATH="/app/.venv/bin:$PATH" AI_API_HOST=0.0.0.0 AI_API_PORT=8010
EXPOSE 8010
HEALTHCHECK --interval=10s --timeout=3s --retries=5 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8010/health/live').status==200 else 1)"
CMD ["ai-api"]
