# Phase 1: Foundation and spikes

Status: **Done locally** (2026-11-29). Foundation and all three spikes are done; the only open exit criterion is CI on a pull request, which needs a GitHub repository.

## 1. Foundation (done)

**What.** I ported the skeleton from the reference platform and cut it down to Phase 1 scope. Video-specific code (media, transcription, analysis, vision, Q&A, videos, intelligence, auth, uploads, processing) was left out; each piece comes back, adapted, in the phase that needs it.

| Area           | What exists now                                                                                                                                                                                                                                                                                   |
| -------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Repo           | pnpm workspace (`apps/api`, `apps/web`, `packages/contracts`), `services/ai` (uv, Python 3.12), `Makefile`, `.env.example`, `.gitignore` (keeps `data/private/` and `evals/private/` out of git)                                                                                                  |
| Compose        | Postgres 16 + pgvector, Redis 7 (`noeviction`, AOF), SeaweedFS (S3) + bucket/CORS/lifecycle init, one-shot `migrate`, the API container, an opt-in observability profile                                                                                                                          |
| Ports          | Offset from the reference (Postgres 5433, Redis 6380, S3 8334, API 3010, AI 8010, web 4010, Grafana 3011), so both stacks can run at once                                                                                                                                                         |
| NestJS API     | Zod-validated config (fails fast), pino logging, RFC 9457 errors, `/health/live` and `/health/ready` with real checks (Postgres, Redis, S3 HeadBucket, AI service as non-critical), Drizzle migration `0000` (extensions + `lp_api_rw` / `lp_ai_rw` group roles), dependency-cruiser module rules |
| Python service | pydantic-settings config, structlog, OTel, FastAPI `ai-api` with health (Postgres, Redis, Ollama), `ai-worker` (spike queue only), LLM client (Ollama, replay, content-addressed cache, repair loop)                                                                                              |
| Model routing  | `Settings.model_for(task)`: one model per task (`extract`, `adjudicate`, `relate`, `plan`, `synthesize`, `write_lesson`, `practice`, `qa`, `judge`, `vision`), overridable via `MODEL_<TASK>` (ADR-007)                                                                                           |
| Contracts      | `pipeline.json` now lists stages per job type (`source`, `curriculum`, `lesson`; ARCHITECTURE §6); the stage-job and progress-event schemas carry `jobType` and `sourceId` / `spaceId` / `lessonId`; generated TS + Pydantic, with a staleness check                                              |
| Web            | Placeholder page that shows the API's readiness report (the learning UI comes in Phase 6)                                                                                                                                                                                                         |
| CI             | Lint, typecheck, unit tests, migrations, integration tests and the CPU image build for both languages, with path filters (not yet run on GitHub: there's no repo or remote yet)                                                                                                                   |

**Moved to Phase 2:** the stage runner, the reconciler and the queue producer. They depend on the job and stage tables, which are created in Phase 2.

### Verified locally (2026-11-29)

| Check                                                  | Result                                                                                                                                                                                                                                                                              |
| ------------------------------------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `make infra && make migrate` from a fresh `.env`       | ✅ Containers healthy; bucket, CORS and lifecycle set; login roles created                                                                                                                                                                                                          |
| `make up` (API container)                              | ✅ Healthy                                                                                                                                                                                                                                                                          |
| API `/health/ready`                                    | ✅ `ok`: Postgres, Redis, storage, AI service all up (and `degraded` with the AI service stopped)                                                                                                                                                                                   |
| AI `/health/ready`                                     | ✅ `ok`: Postgres, Redis, Ollama up                                                                                                                                                                                                                                                 |
| `make check` (lint, typecheck, unit tests, contracts)  | ✅ API 11 tests, Python 23 tests, contracts up to date                                                                                                                                                                                                                              |
| API integration tests (real Postgres, Redis, S3)       | ✅ 3/3                                                                                                                                                                                                                                                                              |
| Python integration test (real Postgres, Redis, Ollama) | ✅ 1/1                                                                                                                                                                                                                                                                              |
| Cross-language queue spike (Node → Python BullMQ)      | ✅ 6/6 automated scenarios (round trip, jobId dedupe, retry with backoff, unrecoverable error, progress events, lock renewal during 20 s of blocking work). The crash and SIGTERM scenarios are manual in the reference and weren't re-run; the BullMQ and worker code is unchanged |
| Ollama models already on disk                          | `qwen3:4b`, `qwen3:8b`, `qwen3-vl:4b`, `qwen3-embedding:0.6b` (from the reference project); nothing downloaded                                                                                                                                                                      |

## 2. Spikes

### Spike A: parsers (done, ADR-010 accepted: Docling)

- **Downloads (approved):** OpenStax _Principles of Marketing_ and _Entrepreneurship_ (CC BY-NC-SA 4.0) and a 1920 public-domain library scan, recorded in `evals/golden/SOURCES.md`; Docling, Marker, Unstructured, PyMuPDF4LLM in `spikes/parsers/` (Marker and Unstructured in their own environments); Homebrew `poppler` and `tesseract`.
- **Ground truth:** 15 pages labelled by hand (8 textbook, 3 scan, 4 from your book including a photographed handwritten page). Fewer than the ~60 planned; each page takes real labelling time. Tooling: `spikes/parsers/gt_lines.py`.
- **Method fix found on the way:** Docling joins paragraphs across page breaks, so the first run (non-adjacent pages in one PDF) showed false merges. Quality is now measured one page per PDF; speed on 20 consecutive pages after a warm-up.
- **Results:** [BENCHMARKS.md](../BENCHMARKS.md#spike-a-pdf-parsers-adr-010). Docling: equal on prose, best tables, fastest (0.21 s/page born-digital, ~0.8 s/page scanned), 1.6 GB peak. Needed regardless of parser: our own header/footer removal, section tree from bookmarks and fonts, an index-page parser, an OCR fallback for image-only pages.

### Spike C: OCR (done, ADR-011 accepted: Apple Vision via Docling; RapidOCR fallback)

- Printed scans: Tesseract, Apple Vision and RapidOCR all ~0.96; Docling + Apple Vision 0.99 in context.
- Handwriting (1 page): RapidOCR 0.65, Apple Vision 0.31, Tesseract 0.
- Qwen3-VL 4B produced no transcription (reasons until its budget runs out; ~200 s per page with 6,144 tokens). Not used for page OCR.

### Spike B: models (done, ADR-008 accepted; on-disk Qwen3 models only)

- Input: chapter 1 of the marketing textbook as 9 analysis units, with its 52 author-written Key Terms as the recall reference (`evals/golden/extraction/`, built with Docling; section boundaries from bookmarks because Docling missed the "1.7" heading).
- Extraction: both models 9/9 valid, 100% valid citations, no repairs. **Qwen3 8B: 83% key-term recall vs 64% for 4B**, 79 s vs 32 s per section; claim support 89% vs 96% (8B's misses are mostly heading-only citations, fixable in code).
- Lessons: both valid; 8B cites evidence on 75% of "stated" parts (4B 57%); lessons are thin and need a stricter validator and retrieval-style questions (Phase 5).
- Decision: **extraction moves to Qwen3 8B** (`MODEL_EXTRACT` default changed); four books then take ~5–6 h overnight for the knowledge layer.

### Memory check (done)

Qwen3 8B at an 8k context: 5.6 GB, free memory down to 12%. Docling: 1.7 GB peak. **Both at once: 5% free, +1.8 GB swap, Docling 2.3× slower**, which confirms the `ml` queue must run one model at a time. Swap was already ~10 GB at baseline with desktop apps open; Docker Desktop's VM limit (8 GB, containers use ~0.3 GB) is worth lowering to 4 GB.

## Exit criteria

| Criterion                                                                                  | Status                                                                       |
| ------------------------------------------------------------------------------------------ | ---------------------------------------------------------------------------- |
| `make up && make ai` brings up the stack from a clean clone using only the README          | ✅ Locally (not yet from a fresh clone on another machine)                   |
| Both readiness endpoints run real checks                                                   | ✅                                                                           |
| CI green on a PR                                                                           | ⏳ No GitHub repository yet                                                  |
| Spikes A, B, C documented; ADR-008, ADR-010, ADR-011 accepted or revised with measurements | ✅ All three documented in BENCHMARKS.md; ADR-008, ADR-010, ADR-011 accepted |
