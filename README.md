# Source Learning Platform

> Master any topic from the sources you already own.

A personal learning platform. You create a **space** for a topic ("Marketing"), upload your books, and describe your goal ("I'm a software engineer starting a SaaS; I want practical marketing for an early-stage product"). The platform reads every book and builds **one curriculum organised by concept**, not book by book:

- a **learning path** of modules and lessons, prerequisites first, tailored to your goal, which you can edit;
- **lessons** in plain language that combine what the books say and show where they agree or disagree;
- a **citation on every claim** (book, chapter, page) that opens the book at the highlighted passage;
- an **Atlas** (one page per concept) and a **concept map** of how ideas connect;
- **retrieval practice**, **flashcards with spaced repetition** (FSRS), apply-it exercises, and progress by concept;
- an **Ask** chat grounded in your sources that separates "From your sources" from "AI interpretation".

Everything runs locally on a 16 GB MacBook Pro (M1 Pro) with models served by Ollama. Uploads stay private; nothing leaves the machine unless you turn on a hosted model for a space.

It's also a portfolio project for backend and AI engineering. It reuses the architecture and patterns of the [Video Intelligence Platform](https://github.com/jeffrey-almanzar/video-Intelligence-platform), and adds the hard new part: merging several 400k-token books into one grounded curriculum with small local models.

> **Status: Phase 3 done (extraction per book).** Books upload, parse into citable blocks, and are turned into cited claims and book concepts with in-book relations; every claim cites its own source. Phase 4 (merging concepts across books) is next. See the [roadmap](docs/ROADMAP.md) and the [Phase 3 note](docs/phases/PHASE_3_EXTRACTION.md).

---

## Architecture at a glance

```mermaid
flowchart LR
  subgraph Client
    WEB[Next.js web app<br/>+ PDF viewer]
  end
  subgraph Core["NestJS API (modular monolith)"]
    API[REST + SSE<br/>spaces, sources, curriculum,<br/>learning / FSRS, ask]
  end
  subgraph Data
    PG[(PostgreSQL + pgvector)]
    RD[(Redis / BullMQ)]
    S3[(S3 / SeaweedFS)]
  end
  subgraph AI["Python AI service"]
    FA[FastAPI: Ask, search, feedback]
    WK[Pipeline workers:<br/>parse → extract → align → plan → write]
  end
  subgraph Inference["Local inference (host, Metal)"]
    OL[Ollama: Qwen3 4B / 8B, embeddings, VL]
    LY[Layout + OCR models]
  end

  WEB -- REST/SSE --> API
  WEB -- presigned upload / viewer --> S3
  API --> PG
  API -- enqueue --> RD
  RD -- consume --> WK
  WK --> S3
  WK --> PG
  WK --> OL
  WK --> LY
  API -- internal HTTP --> FA
  FA --> PG
  FA --> OL
```

**How books become a curriculum** (details in [CURRICULUM_DESIGN.md](docs/CURRICULUM_DESIGN.md)):

```
per book (goal-independent, cached, reused across spaces)
  parse (layout-aware, OCR for scans) → blocks with page + bbox
  extract (Qwen3 8B, per section)     → concepts + claims, each citing blocks
  merge within the book               → book concepts
per space (goal-independent)
  align across books (entity resolution) → canonical concepts
  relations + prerequisite DAG           → concept graph
per goal (cheap to redo)
  plan: select, group, order             → modules and lessons
  write lessons from evidence packs (Qwen3 8B), verify every citation
  generate practice items
```

---

## Running it locally

**Prerequisites** (Apple Silicon Mac, 16 GB+ RAM): Docker Desktop, Node.js 24+ with pnpm 10, [uv](https://docs.astral.sh/uv/), and [Ollama](https://ollama.com) installed natively (not in Docker).

```bash
make setup       # pnpm install + uv sync, creates .env from .env.example
```

```bash
make models      # pulls the default Qwen3 models into Ollama (~11–12 GB; skips ones already present)
```

```bash
make up          # Postgres, Redis, SeaweedFS (S3), migrations, NestJS API (Docker)
```

```bash
make ai          # Python ai-api + ai-worker, native on the host (Metal access)
```

```bash
make web         # placeholder page on http://localhost:4010 showing system status
```

Then `make upload FILE=book.pdf SPACE_TITLE="Marketing"` uploads a PDF and follows its processing, and http://localhost:4010/dev/viewer/<sourceId> shows its pages with the stored block boxes. `make check` runs lint, type checks and unit tests (what CI runs); `make help` lists every command. Host ports are offset from the Video Intelligence Platform's (API 3010, AI 8010, web 4010, Postgres 5433, Redis 6380, S3 8334), so both stacks can run side by side.

---

## Tech stack

| Layer      | Technology                                                                                                                     |
| ---------- | ------------------------------------------------------------------------------------------------------------------------------ |
| Frontend   | Next.js (App Router), React, TypeScript (strict), pdf.js                                                                       |
| API        | NestJS, TypeScript (strict), Drizzle ORM, `ts-fsrs`                                                                            |
| AI service | Python 3.12, FastAPI, LangGraph, Pydantic v2, psycopg 3                                                                        |
| Parsing    | Layout-aware PDF parser chosen by a measured bake-off (Docling, Marker, Unstructured, PyMuPDF4LLM); Apple Vision OCR for scans |
| Models     | Qwen3 4B / 8B, Qwen3-Embedding 0.6B, Qwen3-VL 4B (figures only), via Ollama; hosted models optional per task                   |
| Data       | PostgreSQL 16 + pgvector, Redis 7, S3 (SeaweedFS locally)                                                                      |
| Queue      | BullMQ (Node producer, Python consumer)                                                                                        |
| Ops        | Docker Compose, GitHub Actions, OpenTelemetry                                                                                  |

---

## Documentation

| Doc                                                   | Purpose                                                                                        |
| ----------------------------------------------------- | ---------------------------------------------------------------------------------------------- |
| [ARCHITECTURE.md](docs/ARCHITECTURE.md)               | Product and learning design, services, ingestion and parsing, pipelines, failure handling, API |
| [CURRICULUM_DESIGN.md](docs/CURRICULUM_DESIGN.md)     | The core problem: from several long books to one grounded curriculum; the citation model       |
| [EVALUATION.md](docs/EVALUATION.md)                   | How we measure parsing, grounding and curriculum quality, and the baseline it must beat        |
| [TECHNICAL_DECISIONS.md](docs/TECHNICAL_DECISIONS.md) | ADRs with trade-offs, and the **open decisions** awaiting approval                             |
| [DATABASE_SCHEMA.md](docs/DATABASE_SCHEMA.md)         | Schema, citation integrity, learner state, ownership                                           |
| [ROADMAP.md](docs/ROADMAP.md)                         | Phases with verifiable exit criteria, and risks                                                |
| [Phase notes](docs/phases/)                           | What each phase built, measured and left open                                                  |

---

## Engineering principles

1. Every claim a learner reads traces back to blocks of a source, and so to a page and a region. Citations are IDs handed out and checked by code, stored with foreign keys.
2. Code builds structure (merging, graphs, ordering, budgets, checks); models read, judge and write in small, schema-bound calls.
3. Goal-independent work is computed once; changing your goal re-plans in minutes.
4. Every pipeline stage is idempotent, retryable, resumable and observable.
5. No quality or speed claim without a measurement; estimates are labelled as estimates.
6. Your books stay private: no book text in the repository, logs or a hosted API unless you enable it.
7. Tests ship with features; secrets come only from the environment.
