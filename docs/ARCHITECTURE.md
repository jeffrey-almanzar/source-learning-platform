# Architecture

Status: **Proposed** (Phase 0). Last updated: 2026-11-29.

This document describes the target architecture: what the product does for a learner, what each part of the system does, how sources become a curriculum, and how the system behaves when things fail. The core AI problem (merging several books into one curriculum) has its own document, [CURRICULUM_DESIGN.md](CURRICULUM_DESIGN.md). Evaluation is in [EVALUATION.md](EVALUATION.md). Decisions are justified in [TECHNICAL_DECISIONS.md](TECHNICAL_DECISIONS.md) (`ADR-NNN`).

The system reuses the architecture of the [Video Intelligence Platform](https://github.com/jeffrey-almanzar/video-Intelligence-platform) (the "reference"), which is built and measured. Where this document says "as in the reference", the pattern is proven there and only adapted here.

---

## 1. Goals and non-goals

### Goals

- Turn a set of long sources (books as PDF, born-digital or scanned) into **one curriculum organised by concept**, tailored to a stated goal.
- Every claim a learner reads is **traceable to a passage** (book, chapter, page, highlighted region).
- Support learning, not just reading: retrieval practice, spaced repetition, application exercises, progress by concept.
- Run the full product **locally on an M1 Pro with 16 GB**, with Ollama models and no paid APIs; keep a configuration-only path to hosted models and a cloud deployment.
- Asynchronous, resumable, idempotent processing: a crash at hour two of a four-hour build loses minutes, not hours.

### Non-goals (for the first version)

- Sharing spaces, teams, or public content. Uploads are private to their owner.
- DRM removal, password cracking, or downloading books from sites whose terms forbid it (ADR-024).
- Real-time collaborative editing of lessons.
- Mobile apps (the web app should work on a tablet for reading and review).
- Formats beyond PDF in the first phases (EPUB comes later; ADR-009).

---

## 2. System context

```mermaid
flowchart TB
  user([Learner]) --> web[Next.js web app]
  web -->|REST + SSE, cookie auth| api[NestJS API]
  web -->|presigned multipart PUT / short-lived GET for the PDF viewer| obj[(Object storage: S3 / SeaweedFS)]

  api --> pg[(PostgreSQL + pgvector)]
  api -->|BullMQ producer| redis[(Redis)]
  api -->|internal HTTP, service token| aiapi[Python FastAPI]
  api -->|SUBSCRIBE progress| redis

  redis -->|BullMQ consumer| worker[Python pipeline worker]
  worker --> obj
  worker --> pg
  worker -->|PUBLISH progress| redis
  worker --> ollama[Ollama]
  worker --> layout[Layout + OCR models in-process]
  aiapi --> pg
  aiapi --> ollama

  subgraph host["Mac host (native, Metal GPU / Neural Engine)"]
    worker
    aiapi
    ollama
    layout
  end
  subgraph docker["Docker Compose"]
    api
    pg
    redis
    obj
  end
```

As in the reference, AI inference runs natively on the Mac because Docker on macOS can't use the Apple GPU (ADR-004). Everything else runs in Docker Compose. In the cloud, the same Python code runs in containers.

---

## 3. Product and learning design

You asked for a learning path, lessons, citations, a concept map, checks and a chat. All of those are here. The proposal below changes the **structure** around them, for reasons from learning research and from what the pipeline can do well.

### 3.1 What changes, and why

| Your starting point                   | Proposal                                                                                                                                                                                             | Why                                                                                                                                                                                                                                                                   |
| ------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Lessons are the unit                  | **Concepts are the unit.** Lessons, cards, questions, mastery and the map all hang off concepts.                                                                                                     | Progress means "what do I understand", not "what have I read". A concept taught in lesson 3 and used in lesson 9 has one mastery score. Concept IDs also survive re-planning (CURRICULUM_DESIGN §4.5), so progress isn't lost when the plan changes.                  |
| One view: the path                    | **Two views: Path and Atlas.** The Path is the guided sequence. The Atlas is the reference: one page per concept (definition, what each book says, related concepts, where it's taught, your cards). | A guided path is best the first time through; a reference is what you need a week later ("what did the books say about pricing anchors?"). Both are views over the same concept graph, so they cost little extra.                                                     |
| You describe what you already know    | **Self-description plus an optional 5-minute placement check** built from the concept graph                                                                                                          | People misjudge what they know. Ten well-chosen questions on prerequisite concepts let the plan skip what you really know and keep what you only think you know.                                                                                                      |
| Checks for understanding              | **Retrieval practice inside every lesson, spaced review across lessons, interleaved**                                                                                                                | Retrieving an answer strengthens memory more than re-reading (the testing effect). Spacing reviews over days beats massing them. Mixing topics in review (interleaving) helps you tell concepts apart. These are among the most robust findings in learning research. |
| Flashcards with spaced repetition     | **FSRS scheduler** (ADR-021), cards generated per concept, editable and suspendable                                                                                                                  | FSRS is the modern open-source scheduler (used by Anki), fitted on large review datasets; it needs fewer reviews than SM-2 for the same retention. Cards must be editable because generated cards are sometimes wrong or trivial.                                     |
| (implicit) reading lessons            | **Apply-it exercises in your context** in each lesson and module                                                                                                                                     | Your goal is practical. Transfer comes from using an idea on your own problem ("write the positioning statement for your SaaS"), not from recognising it. Feedback is labelled AI interpretation.                                                                     |
| Concept map                           | **Map at two zoom levels**: modules, then a concept's neighbourhood, coloured by mastery                                                                                                             | A map of 300 concepts is unreadable. Module-level overview plus a 1–2-hop neighbourhood is legible and still shows how ideas connect.                                                                                                                                 |
| (implicit) the app replaces the books | **"Read more" pointers to the best passages** in the original books                                                                                                                                  | The books are better writing than any generated lesson. The app should send you to the right 6 pages, not keep you away from them.                                                                                                                                    |
| Agree / disagree                      | **Perspectives as first-class content**, shown side by side per book, labelled "synthesis"                                                                                                           | Disagreements are often differences of context (enterprise vs early-stage). Showing the actual claims side by side lets you judge, and protects against the model inventing a conflict.                                                                               |

### 3.2 The learner's journey

```mermaid
flowchart LR
  A[Create space] --> B[Upload books] --> C[Describe goal,<br/>prior knowledge, depth]
  C --> D[Processing:<br/>progress per book and stage]
  D --> E[Optional placement check]
  E --> F[Review the plan:<br/>reorder, mark known, go deeper]
  F --> G[Learn: lesson → check → apply]
  G --> H[Daily review:<br/>FSRS queue, interleaved]
  G --> I[Atlas / Map / Ask]
  H --> G
```

### 3.3 Learning features

| Feature            | Description                                                                                                                                                                                                         | Built in                   |
| ------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------- |
| Learning path      | Modules → lessons, prerequisites first, each lesson tagged with why it's included for your goal. Editable.                                                                                                          | Phase 5–6                  |
| Lessons            | Fixed structure: why it matters → the idea → what the sources say → example → common mistakes → check yourself → apply it → read more (CURRICULUM_DESIGN §6.1)                                                      | Phase 5–6                  |
| Citations          | Every "from your sources" or "synthesis" statement cites passages; click to open the PDF at the page with the passage highlighted                                                                                   | Phase 2 (resolver), 6 (UI) |
| Atlas              | One page per concept: definitions per book, perspectives, related concepts, prerequisite chain, lessons, cards                                                                                                      | Phase 6                    |
| Concept map        | Module-level map and concept neighbourhood, prerequisite edges directed, coloured by mastery                                                                                                                        | Phase 6                    |
| Placement check    | Optional, ~10 questions on likely-known prerequisite concepts; results mark concepts as known or to review                                                                                                          | Phase 7                    |
| Checks in lessons  | 2–4 retrieval questions per lesson, answered immediately, with the cited passage shown after answering                                                                                                              | Phase 7                    |
| Flashcards + FSRS  | Cards per concept; a daily review queue interleaved across modules; edit, suspend, or report a card                                                                                                                 | Phase 7                    |
| Apply-it exercises | Per lesson and per module; you write an answer; AI feedback against the rubric from the sources (labelled interpretation)                                                                                           | Phase 7                    |
| Progress           | Per concept mastery (from reviews and checks), per module completion, retention forecast from FSRS, streak-free (no guilt mechanics)                                                                                | Phase 7                    |
| Ask                | Chat grounded in the space's sources, with citations, labelled "From your sources" / "Includes AI interpretation" / "Not covered in your sources"; scoped to the current lesson's concepts when asked from a lesson | Phase 8                    |

**Mastery model (simple on purpose).** A concept's mastery is computed from the FSRS retrievability of its cards and the recent results of its check questions, as a number from 0 to 1 with the evidence count shown. Bayesian Knowledge Tracing or similar models are possible later, but with one learner there's not enough data to fit them, and a transparent formula is easier to trust.

---

## 4. Services and responsibilities

### 4.1 Next.js web app (`apps/web`)

- Spaces, upload (resumable multipart straight to storage), processing view (SSE), plan editor, lesson reader, Atlas, concept map, review sessions, Ask.
- **PDF viewer** (pdf.js) that opens a source at a page and highlights citation bounding boxes. The PDF is fetched with a short-lived presigned GET scoped to that object (ADR-028).
- No business logic, no database access. Talks only to the NestJS API through same-origin rewrites (as in the reference).

### 4.2 NestJS API (`apps/api`): modular monolith

| Module       | Responsibility                                                                                                                                          |
| ------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `auth`       | Accounts, Argon2id, JWT access + rotating refresh tokens (ported from the reference)                                                                    |
| `spaces`     | Space aggregate, learner profile (versioned), which sources belong to the space                                                                         |
| `sources`    | Source aggregate: create, dedupe by checksum per user, status, soft delete                                                                              |
| `uploads`    | S3 multipart session lifecycle (ported)                                                                                                                 |
| `processing` | Job creation for three job types (source, curriculum, lesson), idempotency keys, state machines, the reconciler, cancel and retry (ported and extended) |
| `curriculum` | Read APIs: plan, modules, lessons, concepts, perspectives, graph, citations. Plan edits (validated, then a re-plan job)                                 |
| `learning`   | Cards, FSRS scheduling, reviews, check attempts, exercises, mastery, progress. Real domain logic in TypeScript, no AI (ADR-021)                         |
| `assistant`  | Conversations and messages; proxies to the Python Q&A endpoint and streams over SSE (ported)                                                            |
| `events`     | SSE progress per space and per source (ported)                                                                                                          |
| `health`     | Liveness and readiness with real dependency checks (ported)                                                                                             |

Modules with real rules (`processing`, `learning`, `spaces`) get a pure domain layer with unit tests; thin modules stay plain Nest services (ADR-003, as in the reference). Module boundaries are enforced with a dependency-cruiser rule.

### 4.3 Python AI service (`services/ai`)

One package, two entrypoints, as in the reference: `ai-worker` (BullMQ consumer running pipeline stages) and `ai-api` (FastAPI: Q&A, search, placement-check grading, exercise feedback, health).

```
services/ai/src/lp_ai/
├── config/        # pydantic-settings
├── infra/         # db (psycopg), s3, queue, events, telemetry
├── llm/           # LLMClient protocol, Ollama + OpenAI-compatible + replay backends, cache, routing (ported)
├── parsing/       # PDF probe, parser adapters (Docling / Marker / PyMuPDF), OCR, normalisation → blocks, sections
├── segmenting/    # analysis units, retrieval chunks
├── retrieval/     # embeddings, hybrid search (ported)
├── knowledge/     # extraction, in-book merge, cross-book alignment, relations, DAG, synthesis
├── teaching/      # planning, lesson graph, practice items, placement items
├── grounding/     # citation validation, support checks, labels (shared by every stage)
├── qa/            # Ask graph (ported, adapted to blocks)
├── pipeline/      # stage registry per job type, runner, idempotency, error taxonomy (ported)
├── api/           # FastAPI routers
└── eval/          # evaluation harness and metrics
```

### 4.4 Infrastructure

| Component                | Role                                        | Local                 | Cloud (later)                      |
| ------------------------ | ------------------------------------------- | --------------------- | ---------------------------------- |
| PostgreSQL 16 + pgvector | System of record, vectors, full-text search | Docker                | RDS / Aurora PostgreSQL            |
| Redis 7                  | BullMQ queues, progress pub/sub             | Docker (`noeviction`) | ElastiCache                        |
| Object storage           | Original PDFs, parse artifacts, LLM cache   | SeaweedFS (ADR-027)   | S3 (SSE-KMS)                       |
| Ollama                   | LLM and embedding inference                 | Native on host        | GPU container (vLLM) or hosted API |
| Layout / OCR models      | Parsing                                     | In-process, native    | CPU or GPU container               |

---

## 5. Ingestion and parsing

### 5.1 Upload and validation

Uploads go straight from the browser to object storage with presigned multipart URLs (ported from the reference). The `probe` stage then checks the file server-side, never trusting the browser's MIME type:

- Real PDF header and structure (opened with `pypdfium2` in the worker, with a timeout).
- **Encryption**: a PDF that needs a password to open is rejected with `SOURCE_ENCRYPTED` (ADR-024). The app never tries to remove protection.
- Page count and size limits (configurable; default 1,200 pages, 500 MB).
- Per-page text-layer check: characters per page, share of unmappable glyphs, and whether the text layer agrees with what's visible. This decides, page by page, whether OCR is needed (§5.3).
- SHA-256 checksum: if the same user already uploaded this file, the existing processed source is reused (ADR-023).
- Basic metadata: title, authors from PDF metadata (editable), PDF page labels (the printed numbering), outline (bookmarks).

### 5.2 Layout-aware parsing

Real books need: multi-column reading order, removal of running headers, footers and page numbers, footnotes separated from body text and linked to their reference, tables kept as tables, figures with their captions, sidebars and callout boxes, and hyphenation repaired.

**The parser is chosen by measurement in Phase 1** (ADR-010), behind a `DocumentParser` interface so it can be swapped or mixed per page type:

| Candidate        | Approach                                                                                  | Strengths (to verify)                                                                                                   | Concerns (to verify)                                                                 |
| ---------------- | ----------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------ |
| **Docling**      | Layout model + table structure model + optional OCR; MIT                                  | Page and bounding-box provenance for every item (what citations need), structured document model, macOS OCR integration | Speed per page on CPU/MPS; memory while loaded                                       |
| **Marker**       | Surya layout/OCR models → Markdown/JSON; GPL code, model weights under a separate licence | Often strong reading order and equations                                                                                | Licence limits a future hosted product; provenance granularity                       |
| **Unstructured** | `hi_res` strategy with a detection model; Apache-2.0                                      | Element types (Title, NarrativeText, Table, Footer…)                                                                    | Heavier dependency tree; open-source path less actively improved than its hosted API |
| **PyMuPDF4LLM**  | No ML; uses the text layer and heuristics                                                 | Very fast; a good baseline and fallback for clean born-digital pages                                                    | No real layout understanding; can't help scanned pages                               |

The bake-off (Phase 1, Spike A) runs every candidate on a **stratified page set**: plain prose, two columns, footnotes, tables, figures with captions, sidebars, front matter, and scanned pages. Half the set comes from openly licensed books (committed to the repo with hand-made ground truth), half from your own books (results kept local; only aggregate numbers committed). Metrics: text accuracy (normalised edit distance against hand-corrected text), reading-order accuracy, header/footer leakage, footnote separation, table structure score, heading detection F1, provenance availability (page + bbox), seconds per page, peak memory. Details in [EVALUATION.md §2](EVALUATION.md#2-parsing).

### 5.3 Scanned pages

- **OCR engine, not a vision LLM, for full pages** (ADR-011). Candidates: Apple's Vision framework via `ocrmac` (native, fast, good on printed text), RapidOCR or Tesseract on Linux and CI. Measured in Phase 1, Spike C.
- A vision LLM (Qwen3-VL 4B) reads a full page in the order of tens of seconds locally (the reference measured ~45 s per frame). A 300-page scanned book would take hours that way. The vision model is used only for **figures** (diagrams, charts) that a lesson might need, and as a fallback on pages where OCR confidence is very low.
- Scanned pages carry `ocr = true` and a confidence; citations from them show a small "OCR" marker, and low-confidence blocks are excluded from verbatim-quote checks.

### 5.4 Normalisation into blocks

Parser output (whichever wins) is normalised by our code into **blocks** and **sections** (DATABASE_SCHEMA §3.4):

1. Map parser items to block kinds: `paragraph`, `heading`, `list_item`, `table`, `figure`, `caption`, `footnote`, `quote`, `code`, `equation`, `sidebar`.
2. Remove page furniture: repeated lines at the same position on many pages (headers, footers, page numbers), even if the parser missed them.
3. Join paragraphs split across pages or columns; keep every fragment's bbox.
4. Link footnotes to the paragraph with the matching marker.
5. Build the section tree from PDF bookmarks when they exist; otherwise from heading blocks (font size, numbering patterns); otherwise one flat section per ~10 pages (with a warning).
6. Tag front and back matter; keep the back-of-book index as structured data (term → page labels).
7. Assign ordinals (`B{n}`), token counts, and the page label for each block.

The full parser output is stored in object storage (for debugging and re-normalisation without re-parsing); blocks and sections go to Postgres.

---

## 6. Processing pipelines

### 6.1 Three job types

Durable orchestration is BullMQ + Postgres, with chained per-stage jobs, deterministic job IDs, and a reconciler, exactly as in the reference (ADR-005, ADR-006). What's new is that there are three kinds of job:

```mermaid
flowchart TB
  subgraph S["Source job (one per uploaded book; reused across spaces)"]
    s1[probe] --> s2[parse] --> s3[segment] --> s4[embed] --> s5[extract] --> s6[merge_in_book] --> s7[finalize_source]
  end
  subgraph C["Curriculum job (one per space build or re-plan)"]
    c1[align] --> c2[relate] --> c3[plan] --> c4[synthesize_selected] --> c5[write_first_module] --> c6[publish]
  end
  subgraph L["Lesson jobs (one per lesson; background, prioritised)"]
    l1[write_lesson] --> l2[generate_practice]
  end
  S -->|all sources in the space ready| C
  C -->|after publish, in path order| L
```

| Job        | Trigger                                                                                          | Stages skipped when…                                                             |
| ---------- | ------------------------------------------------------------------------------------------------ | -------------------------------------------------------------------------------- |
| Source     | Upload complete (and no existing processed source with the same checksum)                        | `parse` OCR branch skipped for born-digital pages                                |
| Curriculum | All sources ready; a source added or removed; profile changed; plan edited                       | `align` and `relate` skipped when the source set is unchanged (re-plan only)     |
| Lesson     | Curriculum published (background, in path order); user opens an unwritten lesson (high priority) | `generate_practice` skipped if the lesson's concepts already have practice items |

### 6.2 Stages

| Stage                 | Queue | Kind                       | What it does                                                                                       | Output                                                   |
| --------------------- | ----- | -------------------------- | -------------------------------------------------------------------------------------------------- | -------------------------------------------------------- |
| `probe`               | `io`  | deterministic              | Validate PDF, encryption, limits, checksum, metadata, per-page text-layer check                    | `sources` metadata, `source_pages`                       |
| `parse`               | `ml`  | layout models + OCR        | Parse, OCR where needed, normalise into blocks and sections (§5)                                   | `source_sections`, `source_blocks`, parse artifact in S3 |
| `segment`             | `io`  | deterministic              | Analysis units and retrieval chunks (CURRICULUM_DESIGN §4.2)                                       | `source_chunks`, units artifact in S3                    |
| `embed`               | `ml`  | embedding model            | Embed retrieval chunks; full-text vectors                                                          | `source_chunks.embedding`                                |
| `extract`             | `ml`  | LLM 8B (LangGraph)         | Per-unit concepts, claims, examples with block citations                                           | `claims`, `claim_evidence`, `concept_mentions`           |
| `merge_in_book`       | `ml`  | code + LLM 4B              | Book concepts, salience, in-book relations                                                         | `book_concepts`, `book_concept_claims`                   |
| `finalize_source`     | `io`  | deterministic              | Integrity checks (every claim has evidence; every block has a page), swap `active_job_id`          | source `ready`                                           |
| `align`               | `ml`  | code + embeddings + LLM 4B | Cross-book entity resolution                                                                       | `knowledge_graphs`, `concepts`, `concept_members`        |
| `relate`              | `ml`  | code + LLM 4B              | Typed edges, prerequisite DAG                                                                      | `concept_edges`                                          |
| `plan`                | `ml`  | code + LLM 8B              | Relevance, selection, modules, order, lessons, names                                               | `curricula`, `modules`, `lessons`, `lesson_concepts`     |
| `synthesize_selected` | `ml`  | LLM 8B                     | Perspectives for selected multi-source concepts (cached per graph)                                 | `concept_syntheses`, `synthesis_citations`               |
| `write_first_module`  | `ml`  | LLM 8B (LangGraph)         | Lessons of module 1                                                                                | `lessons.content`, `lesson_citations`                    |
| `publish`             | `io`  | deterministic              | Hard gates (all citations resolve; no prerequisite violations), swap `spaces.active_curriculum_id` | curriculum `published`                                   |
| `write_lesson`        | `ml`  | LLM 8B (LangGraph)         | One lesson                                                                                         | `lessons.content`, `lesson_citations`                    |
| `generate_practice`   | `ml`  | LLM 4B or 8B               | Cards, questions, exercises for the lesson's concepts                                              | `practice_items`, `practice_item_citations`              |

**The `ml` queue runs at concurrency 1 locally.** As in the reference, that one setting means layout models, the embedder, Qwen3 4B and Qwen3 8B never sit in memory together. Stages group their calls by model to limit model swaps (each swap costs seconds). The `io` queue can run in parallel.

### 6.3 State machines

Source: `uploading → uploaded → processing → ready | failed`, and `ready → processing` for reprocessing (the old version stays served until the new one finalises).

Space: `draft → building → ready`, `ready → building` on rebuild (the published curriculum stays readable), and `stale` when a source was removed or reprocessed and the curriculum needs a rebuild.

Job and stage states, transitions and guarded SQL updates are as in the reference (§4.3 there).

### 6.4 Idempotency, retries and failure handling

Everything in the reference's table applies (deterministic job IDs, delete-then-insert of stage outputs inside the transaction that marks the stage succeeded, the reconciler, typed retryable vs permanent errors, cooperative cancellation, versioned artifacts with an atomic pointer swap). Additions specific to books:

| Concern                                             | Mechanism                                                                                                                                                        |
| --------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| A 4-hour knowledge build crashes at hour 3          | Every LLM call is cached by content hash in S3 (ported). A retried `extract` replays ~150 finished calls in seconds and continues with the rest.                 |
| Parsing a 600-page book crashes on page 412         | `parse` checkpoints per page batch (e.g. 25 pages) in scratch storage; a retry resumes at the last finished batch.                                               |
| One page can't be parsed (corrupt object, odd font) | The page is marked `parse_failed`, its blocks are missing, and the source still finishes with a warning listing the pages. Only "no usable pages" fails the job. |
| Password-protected PDF                              | `SOURCE_ENCRYPTED`, permanent, with a clear message (ADR-024).                                                                                                   |
| A scanned book is very slow                         | Progress per page batch over SSE; estimated time remaining from measured seconds per page.                                                                       |
| A source is removed from a space                    | The space becomes `stale`; the published curriculum stays readable, citations into the removed source show "source removed"; rebuild re-aligns without it.       |
| Learner progress vs regeneration                    | Learner state attaches to stable `space_concepts` and to card content hashes, not to a curriculum version (ADR-022).                                             |
| Out of memory locally                               | `ml` concurrency 1, `keep_alive: 0` between stages, explicit `num_ctx`, layout models released after `parse`, page-batch size configurable.                      |
| LLM output invalid                                  | Schema-constrained decoding, Pydantic validation, ≤ 2 repair turns, salvage valid parts, deterministic fallbacks (as in the reference).                          |

### 6.5 Progress

As in the reference: the worker publishes `{jobId, stage, progress, status}` to Redis (`space:{id}:events`, `source:{id}:events`) and writes authoritative status to Postgres; NestJS relays SSE; `GET …/status` is the fallback. The processing view shows each book's stage and the curriculum's stage, with time estimates from measured rates.

---

## 7. AI engineering design

### 7.1 Principles (inherited and extended)

1. **Code builds structure; models read, judge and write.** Merging, clustering, graph algorithms, ordering, budgets, citation mapping and checks are code.
2. **Models cite IDs, never locations.** Block, claim, concept and evidence IDs are handed out by code and validated by code (ADR-012).
3. **Small, schema-bound calls** with explicit `num_ctx`, low temperature, and token budgets asserted before each call.
4. **Every output is verified before it's persisted** (CURRICULUM_DESIGN §7.3).
5. **Prompts are versioned** and recorded with every call (`llm_calls`).
6. **Goal-independent work is never redone for a goal change** (CURRICULUM_DESIGN §2).

### 7.2 LLM client and model routing

Ported from the reference: `LLMClient` with Ollama-native and OpenAI-compatible backends, JSON-schema `format`, `keep_alive`, `think` control, repair loop, S3 content-addressed cache, replay backend for CI, one `llm_calls` row and one span per call.

Extended with **per-task routing** (ADR-007): each task (`extract`, `adjudicate`, `relate`, `plan`, `synthesize`, `write_lesson`, `practice`, `qa`, `judge`) maps to a provider and model in configuration. Default: everything local. A space can opt in to a hosted provider for selected tasks; the UI states which tasks send which text where. An Anthropic backend is added alongside the OpenAI-compatible one when that path is first used.

### 7.3 Retrieval

Hybrid retrieval in Postgres as in the reference (ADR-020): Qwen3-Embedding vectors plus `tsvector` full-text, fused with Reciprocal Rank Fusion, filtered to the space's active source versions. Four books give ~1,000–1,500 chunks, so exact vector scan is fast enough; an HNSW index is added only if measurements say so. Full-text configuration follows each source's language.

Retrieval is used in three places: lesson evidence packs, Ask, and the placement check (to find the passage behind each question).

### 7.4 Ask (grounded Q&A)

The reference's LangGraph Q&A graph, adapted:

```text
rewrite (follow-ups) → scope (current lesson's concepts first, then the whole space)
  → retrieve (hybrid over chunks + concept definitions + synthesis points)
  → generate (inline [B…] citations and [inferred] markers, streamed)
  → verify (citation validity, support check, per-sentence labels) → stream answer + citations
```

- Answers are labelled **From your sources**, **Includes AI interpretation**, or **Not covered in your sources**. "Not covered" is a valid, encouraged answer.
- When retrieved passages from different books conflict, the answer is asked to attribute ("Book A says…, Book B says…") instead of blending.
- Citations open the PDF viewer at the passage, like lesson citations.

### 7.5 Evaluation

Summarised here, detailed in [EVALUATION.md](EVALUATION.md): deterministic hard gates (citation resolution, DAG validity, plan validity), measured component quality (parsing, extraction recall against human-authored key-term lists, alignment F1, prerequisite agreement, grounding support), comparison against a RAG baseline, and an honest n = 1 learning-outcome test.

---

## 8. API surface (initial sketch)

All public routes under `/v1`, RFC 9457 Problem Details, cursor pagination, as in the reference.

| Method   | Path                                                              | Notes                                                                               |
| -------- | ----------------------------------------------------------------- | ----------------------------------------------------------------------------------- |
| POST     | `/v1/auth/register` · `/login` · `/refresh` · `/logout`           | Ported                                                                              |
| POST/GET | `/v1/spaces` · `/v1/spaces/:id`                                   | Create, list, get                                                                   |
| PUT      | `/v1/spaces/:id/profile`                                          | Goal, prior knowledge, depth, time; creates a new profile version and a re-plan job |
| POST     | `/v1/spaces/:id/sources`                                          | Start an upload (or attach an existing source by checksum)                          |
| POST     | `/v1/sources/:id/upload/parts` · `/complete`                      | Ported multipart flow; `complete` creates the source job                            |
| DELETE   | `/v1/spaces/:id/sources/:sourceId`                                | Remove from space (space becomes stale)                                             |
| GET      | `/v1/spaces/:id/status` · `/events` (SSE)                         | Processing state                                                                    |
| POST     | `/v1/spaces/:id/builds`                                           | Build or rebuild the curriculum (`Idempotency-Key`)                                 |
| GET      | `/v1/spaces/:id/curriculum`                                       | Plan: modules, lessons, readiness per lesson                                        |
| PATCH    | `/v1/spaces/:id/curriculum`                                       | Plan edits (reorder, mark known, remove, go deeper)                                 |
| GET      | `/v1/lessons/:id`                                                 | Lesson document + resolved citations (enqueues it if not written)                   |
| GET      | `/v1/spaces/:id/concepts` · `/v1/concepts/:id`                    | Atlas                                                                               |
| GET      | `/v1/spaces/:id/graph?level=module\|concept&focus=`               | Map data                                                                            |
| GET      | `/v1/citations/:id` · `/v1/sources/:id/file`                      | Citation → page + bboxes; short-lived presigned GET for the viewer                  |
| GET      | `/v1/spaces/:id/review/queue`                                     | Due cards, interleaved                                                              |
| POST     | `/v1/cards/:id/reviews`                                           | Rating 1–4; FSRS update                                                             |
| PATCH    | `/v1/cards/:id`                                                   | Edit, suspend, report                                                               |
| POST     | `/v1/practice/:id/attempts`                                       | Check question / exercise answers                                                   |
| GET      | `/v1/spaces/:id/progress`                                         | Mastery per concept, module completion, retention forecast                          |
| POST     | `/v1/spaces/:id/placement` · `/placement/answers`                 | Placement check                                                                     |
| POST     | `/v1/spaces/:id/conversations` · `/v1/conversations/:id/messages` | Ask (SSE)                                                                           |
| GET      | `/health/live` · `/health/ready`                                  |                                                                                     |

Internal Python API (service token): `POST /internal/v1/qa`, `/search`, `/exercise-feedback`, `/placement-grade`, `GET /health/*`.

---

## 9. Cross-cutting concerns

### 9.1 Privacy and security

- **Uploads are private.** Every query filters by owner; object keys live under `users/{userId}/sources/{sourceId}/…`; presigned URLs are short-lived and scoped to one object; there is no sharing feature.
- **Book text never leaves the machine** unless you enable a hosted provider for a space (off by default; per-task; shown in the UI).
- **Book-derived data is deleted with the source**: blocks, claims, chunks, embeddings, cached LLM outputs (cache keys are indexed by source so they can be purged), and curricula built on it become stale.
- **Logs and traces never contain book text** (only IDs and counts). A test checks the log output of a pipeline run for block text.
- **Nothing from your books is committed** to the repository: no fixtures, no page images, no recorded LLM responses. Test fixtures and the golden set come from openly licensed books (ADR-025). `.gitignore` covers local data folders.
- **No DRM removal**: encrypted PDFs are rejected; DRM-protected EPUBs (when EPUB arrives) are detected and rejected.
- **Untrusted files**: PDFs are parsed only in workers, with timeouts, page and size limits, and memory limits; never in the API process.
- Auth, cookies, CSRF/Origin checks, rate limits and secrets handling as in the reference.

### 9.2 Observability

OpenTelemetry across NestJS and Python with trace context carried in job data (as in the reference). Metrics specific to this project: seconds per page (parse, OCR), extraction calls per book, drop and downgrade rates per stage, gray-zone pair count, model swaps per job, lesson queue wait time.

### 9.3 Configuration

12-factor, validated at boot. Models per task, `num_ctx`, budgets (tokens per evidence pack, lessons written upfront, page batch size), thresholds (alignment, grounding) and concurrency are configuration, not code.

---

## 10. Evolution path

1. **Hosted models**: per-task routing (ADR-007) moves extraction or synthesis to a hosted model by configuration. The cache keys include the model, so local and hosted outputs never mix.
2. **Cloud deployment**: the same topology as the reference's Phase 7 (ECS for web, API, workers; RDS; ElastiCache; S3), with inference either on a GPU worker (vLLM) or a hosted API. A hosted API removes the GPU fleet entirely, which is the cheaper option for one user.
3. **More source types**: blocks carry a **locator** (page + bbox for PDF; chapter + character offsets for EPUB; start/end ms for a video transcript). A video from the reference platform could become a source in a space by mapping transcript segments to blocks with time locators. The knowledge and teaching layers don't change.
4. **Larger corpora**: per-space corpora stay small; HNSW indexes and incremental alignment handle growth.
