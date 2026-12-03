# Technical Decisions (ADRs)

Each record covers the context, the decision, the alternatives considered and the consequences. Status values: **Proposed** → **Accepted** → (**Superseded by ADR-NNN**). Decisions marked **Inherited** were made and validated in the [Video Intelligence Platform](https://github.com/jeffrey-almanzar/video-Intelligence-platform) (the "reference"); they're restated briefly with what changes here.

Architecture approved on 2026-11-29 with all recommended defaults (open decisions 1–10 below). Your books are a mix of born-digital and scanned PDFs, in English. ADR-008, ADR-010 and ADR-011 were accepted after the Phase 1 model, parser and OCR spikes (results in BENCHMARKS.md).

**Open decisions (now resolved) are listed at the end** ([§ Open decisions](#open-decisions)), each with a recommendation.

| ADR | Title                                                                                | Status                                           |
| --- | ------------------------------------------------------------------------------------ | ------------------------------------------------ |
| 001 | New repository, porting proven code from the reference                               | Accepted (2026-11-29)                            |
| 002 | Monorepo with pnpm workspaces + uv                                                   | Inherited                                        |
| 003 | Modular monolith; Python writes AI artifact tables with its own DB role              | Inherited                                        |
| 004 | Native host inference locally, containers for everything else                        | Inherited                                        |
| 005 | BullMQ across Node and Python; chained per-stage jobs; three job types               | Inherited + extended                             |
| 006 | LangGraph for in-stage AI workflows only                                             | Inherited                                        |
| 007 | Provider abstraction with per-task model routing; local by default                   | Accepted                                         |
| 008 | Local model selection for 16 GB                                                      | **Accepted: Spike B measured**                   |
| 009 | PDF first, EPUB second                                                               | Accepted (2026-11-29)                            |
| 010 | PDF parser chosen by a measured bake-off, behind an interface                        | **Accepted: Docling (Spike A)**                  |
| 011 | OCR engine for scanned pages; vision LLM only for figures                            | **Accepted: Apple Vision via Docling (Spike C)** |
| 012 | Blocks as the citation unit; code-assigned IDs at every level                        | Accepted                                         |
| 013 | Concept-graph pipeline instead of summaries, full context or pure RAG                | Accepted                                         |
| 014 | Separate goal-independent knowledge from goal-dependent teaching                     | Accepted                                         |
| 015 | Cross-book concept alignment as entity resolution                                    | Accepted                                         |
| 016 | Prerequisite DAG from combined signals, enforced by code                             | Accepted                                         |
| 017 | Just-in-time lesson writing with priority                                            | Accepted                                         |
| 018 | Three grounding labels: stated, synthesis, interpretation                            | Accepted                                         |
| 019 | JSON Schema contracts, including the lesson document                                 | Inherited + extended                             |
| 020 | Hybrid retrieval in Postgres                                                         | Inherited                                        |
| 021 | FSRS spaced repetition implemented in the NestJS `learning` module                   | Accepted                                         |
| 022 | Learner state attached to stable concepts, not to curriculum versions                | Accepted                                         |
| 023 | Sources deduplicated per user and reusable across spaces                             | Accepted                                         |
| 024 | Privacy and content rules: private uploads, no DRM removal, no book text in the repo | Accepted (2026-11-29)                            |
| 025 | Layered evaluation on an openly licensed golden set                                  | Accepted (2026-11-29)                            |
| 026 | Seeded dev user until the frontend phase                                             | Accepted                                         |
| 027 | Other inherited stack decisions                                                      | Inherited                                        |
| 028 | In-app PDF viewer (pdf.js) with bounding-box highlights                              | Accepted                                         |
| 029 | Phase 2 implementation decisions                                                     | Accepted (Phase 2)                               |

---

## ADR-001: New repository, porting proven code from the reference

**Context.** The reference platform already has auth, uploads, a cross-language pipeline, an LLM client with caching and replay, hybrid retrieval and a grounded Q&A graph. Two ways to reuse it: add "book" as a new source type there, or start a new repository and port what fits.

**Decision (proposed).** A **new repository**. Port (copy and adapt, with attribution in commit messages) the modules that transfer: `llm/`, `pipeline/`, `infra/`, `retrieval/`, `qa/`, auth, uploads, processing, events, health, contracts tooling, compose, CI.

**Why.**

- **The domain is different at the root.** The reference is per-video: one source → one report. This is per-space: many sources → one curriculum, plus learner state (cards, reviews, mastery) that the reference doesn't have. Making the reference generic ("content platform") would rewrite most of its domain model and blur both stories.
- **The reference is a finished portfolio piece** with measured results. Changing its schema and pipeline would put those numbers at risk.
- **A clean history shows the new skills** (document parsing, entity resolution, graph algorithms, planning, spaced repetition) instead of burying them in a diff against an older project.

**Alternatives.**

- _Add books to the reference repo:_ one deployment, shared code without copying. But a large refactor of a working system, and two products in one repo.
- _Extract shared packages (LLM client, pipeline runtime) into a library used by both:_ the right move if a third project appears. For two projects it's premature: versioning and publishing overhead for code that will still change.

**Consequences.** Some duplicated code between the two repos, which may drift. The `locator` abstraction on blocks (ARCHITECTURE §10) keeps a path open to bring video sources into this platform later, which is the more useful direction of convergence.

---

## ADR-002 to ADR-006 (inherited)

- **ADR-002 Monorepo** with pnpm workspaces (TypeScript) and uv (Python), a top-level `Makefile`. Unchanged.
- **ADR-003 Modular monolith** with selective clean architecture. Python writes AI artifact tables (blocks, claims, concepts, lessons, practice items) with its own Postgres role; NestJS writes identity, spaces, sources, jobs, learner state and conversations. Schema has one owner (Drizzle migrations). Unchanged in principle; the table split is in DATABASE_SCHEMA §1.
- **ADR-004 Native host inference** on macOS (no Metal in Docker). Layout and OCR models also run natively. Unchanged.
- **ADR-005/006 BullMQ, chained per-stage jobs, reconciler.** Extended with a `job_type` (`source`, `curriculum`, `lesson`), each with its own stage registry, and BullMQ **priority** for lesson jobs (a lesson the learner opens jumps the queue). Queues renamed `io` and `ml`. The reference's Spike A results (8/8 scenarios) apply; we re-run its test suite after porting.
- **ADR-006 LangGraph** for in-stage AI workflows (extraction with repair, lesson writing with verification, Ask), not for durable orchestration. Unchanged.

---

## ADR-007: Provider abstraction with per-task model routing; local by default

**Context.** Everything must run locally on 16 GB, and you want a path to hosted models or a cloud deployment. Some tasks (cross-source synthesis, disagreement detection) benefit far more from a stronger model than others (extraction, adjudication).

**Decision.** Keep the reference's `LLMClient` protocol (Ollama native, OpenAI-compatible, replay) and add a **routing table** in configuration: task → provider + model + options. Default: all tasks local. A space can opt in to a hosted provider for named tasks; the UI states which text is sent where. Cache keys include provider and model.

**Alternatives.** A single global model setting (can't use a hosted model only where it pays off); LiteLLM as a gateway (useful later in the cloud; for now a thin routing table is less code than integrating and configuring a proxy).

**Consequences.** Mixed local/hosted runs are possible and reproducible. Evaluations record the routing table.

---

## ADR-008: Local model selection for 16 GB

**Memory budget** (from the reference's measurements on the same machine): macOS and apps ~5–6 GB, Docker VM ~2–3 GB, leaving **~6–8 GB for one resident model**.

| Task                                                                     | Default                             | Approx. memory       | Why                                                                                                         |
| ------------------------------------------------------------------------ | ----------------------------------- | -------------------- | ----------------------------------------------------------------------------------------------------------- |
| Adjudicate, relate, practice (extract moved to 8B: see the result below) | Qwen3 4B Q4_K_M                     | ~2.5–3 GB + KV cache | Many calls; the reference measured 0% schema failures and better key-point coverage than 8B on its map step |
| Plan naming, synthesis, lessons, judge                                   | Qwen3 8B Q4_K_M                     | ~5 GB + KV cache     | Fewer, harder calls where quality matters                                                                   |
| Embeddings                                                               | Qwen3-Embedding 0.6B (1024-d)       | ~0.6 GB              | Measured in the reference; multilingual; instruction-aware                                                  |
| Figures (selective)                                                      | Qwen3-VL 4B                         | ~3–3.5 GB            | Measured in the reference (~45 s per image)                                                                 |
| Full-page OCR                                                            | Apple Vision via `ocrmac` (ADR-011) | small                | Native, fast; not an LLM                                                                                    |
| Layout                                                                   | Parser's own models (ADR-010)       | ~1–2 GB (to measure) | Released after `parse`                                                                                      |

**Rules (inherited):** `OLLAMA_MAX_LOADED_MODELS=1`, `OLLAMA_NUM_PARALLEL=1`, `ml` queue concurrency 1, `keep_alive: 0` at stage end, `num_ctx` explicit (default 8192; KV cache ~0.15 MB per token at fp16, about half with the q8_0 KV cache the reference used).

**Result (Spike B and memory check, 2026-11-29; [BENCHMARKS.md](BENCHMARKS.md#spike-b-local-models-on-extraction-and-lesson-writing-adr-008)).** Only the models already on disk were tested (your choice); newer model families remain a future comparison. On 9 sections of an open textbook, both Qwen3 4B and 8B produced schema-valid output with 100% valid citations and no repairs. 8B found **83% of the chapter's author-written key terms vs 64%** for 4B, and 35% more claims, at **79 s vs 32 s per section**. 4B's claims were better supported (96% vs 89% once heading-only citations are redirected to their paragraph). Lessons: both valid; 8B cited evidence on 75% of "stated" parts vs 57%. Memory: 8B at an 8k context takes 5.6 GB; with Docling loaded at the same time free memory fell to 5% and swap grew 1.8 GB.

**Decision (accepted 2026-11-29).**

| Task                                   | Model                          | Why                                                                                                                                                                                                                                             |
| -------------------------------------- | ------------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Extract (per section)                  | **Qwen3 8B** (changed from 4B) | Recall is the bottleneck: a concept missed here never reaches the curriculum. The extra time (~4.4 h vs ~1.8 h for four books) is spent once per book, overnight, and cached. 4B stays available (`MODEL_EXTRACT=qwen3:4b`) as a faster option. |
| Adjudicate, relate, practice           | Qwen3 4B                       | Small judgments over short inputs; to be measured in Phases 3–5                                                                                                                                                                                 |
| Plan naming, synthesis, lessons, judge | Qwen3 8B                       | Better citation behaviour in lessons; quality matters more than speed                                                                                                                                                                           |
| Embeddings                             | Qwen3-Embedding 0.6B           | Unchanged                                                                                                                                                                                                                                       |
| Page OCR                               | Not an LLM (ADR-011)           | Qwen3-VL returned no transcription                                                                                                                                                                                                              |

Follow-ups for Phase 3: redirect heading-only citations to the next paragraph; raise the per-section concept cap; re-run this comparison with the real schema. For Phase 5: reject uncited "stated" lesson parts, and ask for retrieval-style check questions.

**What will not work on 16 GB:** 14B+ models alongside Docker and a browser; contexts above ~16k tokens; two models at once (for example the layout model and an LLM); fast interactive lesson writing (expect 1–2 minutes per lesson).

---

## ADR-009: PDF first, EPUB second

**Context.** Your books are PDFs, and PDF is the hard format (layout, columns, scans). EPUB is reflowable HTML: far easier to parse, but has no fixed pages, so citations use chapter + position.

**Decision (proposed).** PDF (born-digital and scanned) in Phases 1–8. EPUB as the second format after Phase 8, with a locator of `{chapter href, character offsets}` and the reader showing the passage in an HTML view. Markdown and plain text are supported from Phase 2 **for tests only** (cheap fixtures).

**Alternatives.** EPUB first (quicker early results, but doesn't solve your real files); both at once (doubles parsing work before the core pipeline exists).

---

## ADR-010: PDF parser chosen by a measured bake-off, behind an interface

**Context.** Parsing quality caps everything downstream: a header leaking into body text becomes a "claim"; a wrong reading order breaks an argument in half; a missing bbox breaks a citation. Claims about parser quality online don't match every book.

**Decision.** A `DocumentParser` interface returning a common intermediate (items with kind, text, page, bboxes, reading order). Candidates: **Docling**, **Marker**, **Unstructured**, and **PyMuPDF4LLM** as the no-ML baseline. Phase 1 Spike A runs all four on a stratified ~60-page set and decides with the metrics in EVALUATION §2. Our own normalisation (ARCHITECTURE §5.4) runs on the intermediate, so furniture removal and footnote linking don't depend on the parser.

**Result (Spike A, 2026-11-29; [BENCHMARKS.md](BENCHMARKS.md#spike-a-pdf-parsers-adr-010)).** 15 hand-labelled pages (18 inputs): on prose, Docling, Marker and Unstructured are equivalent (0.96–0.99 text accuracy, reading order ≈ 1.0). Docling has the best tables (cell F1 1.00 vs 0.85 and 0.65) and is fastest on born-digital pages (0.21 s/page vs 0.43 Marker, ~2.7 Unstructured), with ~1.6 GB peak memory, and it keeps per-page provenance when it joins a paragraph across a page break. No parser removes running headers reliably, headings are weak everywhere (F1 ~0.7), and only Marker reads photographed handwriting (0.73; Docling 0). PyMuPDF4LLM has no per-block boxes, so it can't serve the citation model.

**Decision (accepted 2026-11-29).** **Docling is the default parser**, behind the `DocumentParser` interface, with three additions in our normalisation layer that the measurements showed are needed regardless of parser:

1. **Furniture removal** by repetition and position across pages (every parser leaked some headers or page numbers).
2. **Section tree from PDF bookmarks and font statistics**, using parser heading labels only as one signal.
3. **Image-only pages with no extracted text** (photographed notes, full-page figures) go to the OCR fallback chosen in ADR-011, and are flagged in the source's quality report.

The back-of-book index gets a small dedicated parser (Docling reads a three-column index as a table, row by row).

**Why not Marker,** which scored slightly higher on prose and alone handled handwriting: its GPL code and separately licensed model weights would constrain a hosted version (Phase 9), its tables were weaker, and handwriting pages are rare in books. If your other books turn out to rely on handwriting or the per-page fallback proves weak, Marker can be added behind the same interface for those pages only.

**Caveat.** The page set is small (15 pages, 3 books). The parser-regression suite in Phase 2 grows it as more of your books are processed.

---

## ADR-011: OCR engine for scanned pages; vision LLM only for figures

**Context.** Some of your books are scans, and some born-digital books contain image-only pages (your book has photographed handwritten notes). Those pages need OCR; a vision LLM could do it, but it is slow locally.

**Result (Spike C, 2026-11-29; [BENCHMARKS.md](BENCHMARKS.md#spike-c-ocr-engines-adr-011)).** On 3 printed scan pages at 300 dpi: Tesseract 0.965, Apple Vision (accurate) 0.963, RapidOCR 0.963, all 1–2 s per page; inside Docling's pipeline (layout + Apple Vision) 0.991. On 1 handwritten page: RapidOCR 0.65, Apple Vision 0.31, Tesseract 0. Qwen3-VL 4B returned no transcription on any page, at ~58 s per page with a 2,048-token cap and ~200 s with 6,144 (it reasons until the budget runs out, whatever `think` says).

**Decision (accepted 2026-11-29).**

1. **Scanned pages:** Docling's pipeline with **Apple Vision OCR** locally (best measured accuracy in context, native, no extra model in memory). On Linux (CI, cloud), Docling with **Tesseract** or RapidOCR, which measured the same on printed text.
2. **Image-only pages where the layout pipeline extracts no text** (photographed notes, text inside large images): a second pass with **RapidOCR** on the page image, flagged as low-confidence OCR in the source's quality report and in citations.
3. **No vision LLM for page OCR.** Qwen3-VL stays limited to describing selected figures (Phase 3+), and its use there must first be re-measured with a working output setting; a hosted vision model is the upgrade path if you enable one (ADR-007).

**Consequences.** Blocks carry `ocr` and `ocr_confidence`; the UI marks OCR citations; handwriting is supported only on a best-effort basis (roughly two thirds of words right on the one page measured).

---

## ADR-012: Blocks as the citation unit; code-assigned IDs at every level

**Context.** The reference's single most effective hallucination control was segment-ID citations: models cite IDs, code maps them to timestamps. Books need the same, plus multiple derivation levels (claim → concept → synthesis → lesson).

**Decision.** The block (paragraph, list item, table, caption, footnote…) is the atomic citable unit, with page index, page label and bboxes. Every derived artifact references blocks directly or through claims. At each LLM step, code hands out local IDs (`B`, `C`, `K`, `E`), validates every cited ID against the given context, and maps it back. Lessons and syntheses store citations in tables with foreign keys to blocks, so the database itself refuses a citation to a block that doesn't exist.

**Alternatives.** Page-level citations (too coarse to verify; a page has 300–500 words); sentence-level (parsers don't split sentences reliably across layouts, and IDs explode); character offsets into a page's text (fragile across parser versions).

**Consequences.** Citations are verifiable at every level, and the hard gate "every citation resolves to a page and a region" is a SQL query.

---

## ADR-013: Concept-graph pipeline instead of summaries, full context or pure RAG

**Decision.** Extract concepts and claims per section → merge within books → align across books → relations and prerequisite DAG → synthesis → planning → lessons. Full reasoning in [CURRICULUM_DESIGN §2](CURRICULUM_DESIGN.md#2-approaches-considered).

**Consequences.** More stages to build and evaluate. Mitigated by building the pure-RAG approach first as a **baseline** with the same lesson schema, and gating Phase 5 on beating it (EVALUATION §5.1). If the graph pipeline doesn't win, we find out at Phase 5, not Phase 8.

---

## ADR-014: Separate goal-independent knowledge from goal-dependent teaching

**Decision.** Parsing, extraction, merging, alignment, relations and synthesis don't see the learner profile. Planning, lesson writing and practice do.

**Why.** The knowledge layer costs hours locally; changing a goal or adjusting depth should cost minutes. It also makes sources reusable across spaces (ADR-023) and makes each layer testable on its own.

**Trade-off.** A goal-specific nuance can be missed by goal-agnostic extraction. Lesson writing re-retrieves original passages with the goal in the query to compensate.

---

## ADR-015: Cross-book concept alignment as entity resolution

**Decision.** Blocking (embedding kNN + lexical candidates) → automatic merge for clear matches, automatic rejection for clear non-matches → batched LLM adjudication for the gray zone with five outcomes (same, broader, narrower, related, different) → constrained clustering. Broader/narrower creates `part_of` edges instead of merging. Measured with pairwise and B-cubed F1 against your labels.

**Why.** It's a known problem with known methods and metrics. Treating it as "ask the LLM to merge the concept lists" doesn't scale past a few dozen concepts and can't be evaluated.

---

## ADR-016: Prerequisite DAG from combined signals, enforced by code

**Decision.** Combine text cues, definitional dependency, order of introduction across books, and LLM judgment on candidate pairs into one confidence per edge. Code breaks cycles (greedy minimum feedback arc set on the lowest-confidence edges) and validates every plan against the DAG.

**Why.** No single signal is reliable. Order of introduction alone reflects one author's choices; LLM judgment alone is inconsistent across calls. Code guarantees the property the learner relies on (nothing taught before its prerequisites).

---

## ADR-017: Just-in-time lesson writing with priority

**Decision.** At publish, write only the first module. Write the rest in the background in path order. Opening an unwritten lesson enqueues it at high priority and shows progress.

**Alternatives.** Write everything upfront (an extra 1–2 hours before the first lesson, and wasted work if the plan is edited); write only on demand (a 1–2-minute wait on every lesson).

---

## ADR-018: Three grounding labels

**Decision.** `stated` ("From your sources"), `synthesis` (combining or comparing sources), `interpretation` ("AI explanation"). Rules in [CURRICULUM_DESIGN §7.2](CURRICULUM_DESIGN.md#72-grounding-labels).

**Why three.** "Both books agree that…" is not stated by either book; it's an inference over them, and the most error-prone one for small models. Labelling it separately tells the learner where to be careful, and lets us measure it separately.

---

## ADR-019: JSON Schema contracts, including the lesson document

**Decision (inherited + extended).** Queue payloads and progress events as in the reference, plus the **lesson document**, **synthesis document** and **practice item** schemas. Python generates them, NestJS validates and serves them, and the web app renders them, all from one schema with generated TypeScript and Pydantic types. CI fails if generated code is stale.

---

## ADR-020: Hybrid retrieval in Postgres (inherited)

Dense (pgvector) + full-text (`tsvector`) with Reciprocal Rank Fusion, filtered to the space's active source versions. Per-space corpora are ~1–2k chunks, so exact scan is acceptable; add HNSW when measured latency requires it. FTS configuration per source language.

---

## ADR-021: FSRS spaced repetition in the NestJS `learning` module

**Decision.** Use the open-source FSRS algorithm through `ts-fsrs` in NestJS. Store every review in an append-only log so FSRS parameters can be re-fitted to your own history later.

**Why in TypeScript, not Python.** Scheduling is product logic with no AI: deterministic, latency-sensitive, and tied to learner state that NestJS owns. Keeping it in the API keeps the review loop independent of the AI service being up.

**Alternatives.** SM-2 (simpler, older, more reviews for the same retention); a custom model (no data to fit it with one learner).

---

## ADR-022: Learner state attached to stable concepts, not curriculum versions

**Context.** Curricula are regenerated (goal change, new source, better pipeline version). If cards and mastery hang off curriculum rows, every rebuild resets your progress.

**Decision.** A persistent `space_concepts` table holds stable concept identity per space. Each knowledge graph version maps its concepts to stable ones (incremental alignment by member overlap and embedding similarity). Cards, reviews, attempts and mastery reference `space_concepts`; cards keep their FSRS state when their content is unchanged (content hash) or only lightly edited.

**Consequences.** One more mapping step in `align`; a test suite for "rebuild keeps progress".

---

## ADR-023: Sources deduplicated per user and reusable across spaces

**Decision.** A source is owned by a user and identified by checksum per user. Spaces reference sources through a join table. The source job (parse → extract → in-book merge) runs once per source version, whichever spaces use it.

**Why.** "Marketing" and "Business" will likely share a book. Re-processing a book costs an hour or more locally.

---

## ADR-024: Privacy and content rules

**Decision (needs your confirmation).**

1. Uploads are private to their owner. No sharing features in scope.
2. Book text stays on the machine unless a hosted provider is enabled for a space (ADR-007).
3. **No DRM removal or password cracking.** PDFs that need a password to open are rejected (`SOURCE_ENCRYPTED`). PDFs that open without a password are processed, even if they carry permission flags, since any viewer displays their text. DRM-protected EPUBs will be rejected.
4. No downloading from sites whose terms forbid it. The golden set uses openly licensed books downloaded from their publishers.
5. **No text, images or LLM outputs from your books in the repository.** Fixtures, recordings and committed evaluation data come only from openly licensed sources. Results from your books are committed as aggregate numbers only.
6. Deleting a source deletes everything derived from it, including cached LLM outputs.

**Open point inside this ADR:** PDFs with an _owner_ password (restrictions on copying or printing, but no password to open). Recommendation above: process them, because the app only reads the text for your private study, the same as a viewer does, and doesn't remove or bypass the protection in the file. If you prefer the stricter rule, reject them too; it's a one-line policy change.

---

## ADR-025: Layered evaluation on an openly licensed golden set

**Decision (needs your decision on two points).** Hard gates + component metrics + comparative judgments + an n = 1 learning-outcome test, as defined in [EVALUATION.md](EVALUATION.md). The golden set is built from openly licensed textbooks (OpenStax and similar), whose human-written Key Terms, Learning Objectives and indexes serve as references. You label alignment pairs, prerequisite pairs and disagreement cases (~3–4 hours with tooling).

The two points: (1) are you willing to do the labelling; (2) may a hosted model act as judge on the open-licensed golden set (open decisions 4 and 5).

---

## ADR-026: Seeded dev user until the frontend phase

As in the reference: a seeded development user behind an auth guard seam (fails closed in production) until Phase 6, then real auth ported from the reference. The risk is in the pipeline, not in auth.

---

## ADR-027: Other inherited stack decisions

Unchanged from the reference unless a phase finds a reason: Drizzle ORM with SQL migrations as the single schema source, psycopg 3 with explicit SQL in Python; Python 3.12 via uv; NestJS (ESM) + TypeScript + Vitest + oxlint; SeaweedFS as the local S3-compatible store; direct-to-storage multipart uploads with presigned URLs; SSE for progress and streaming answers; OpenTelemetry with trace context in job data; RFC 9457 Problem Details.

---

## ADR-028: In-app PDF viewer (pdf.js) with bounding-box highlights

**Decision.** The web app renders the original PDF with pdf.js, fetched through a short-lived presigned GET for that one object, and overlays highlight rectangles from the cited blocks' bboxes. No page images are generated or stored.

**Alternatives.** Rendering page images server-side (storage cost and a second copy of the book); showing only the extracted text (loses the "see it in the book" trust that citations are for).

---

## Open decisions

**Resolved 2026-11-29: all recommendations accepted.** Kept here for the record.

| #   | Decision                                                         | Recommendation                                                                                                                                                                                                                                                | Trade-off if you choose otherwise                                                                                                                                                         |
| --- | ---------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 1   | **New repo vs adding books to the reference platform** (ADR-001) | **New repo**, porting proven modules; keep a `locator` seam so video can join later as a source type                                                                                                                                                          | Adding to the reference: shared code without copies, but a large refactor of a measured, finished project and a muddier portfolio story                                                   |
| 2   | **Which formats first** (ADR-009)                                | **PDF (born-digital + scanned)** first; EPUB after Phase 8; Markdown/text only as test fixtures                                                                                                                                                               | EPUB first gives quicker early results but doesn't solve your real files                                                                                                                  |
| 3   | **Which models** (ADR-008, ADR-007, ADR-011)                     | Qwen3 4B (extraction and other high-volume steps), Qwen3 8B (synthesis, lessons), Qwen3-Embedding 0.6B, Apple Vision OCR, Qwen3-VL 4B for figures only; re-checked against newer models in Phase 1; everything local by default, hosted per task as an opt-in | All-local is private and free but slow and weakest on disagreement detection; hosted synthesis is the single biggest quality upgrade if you're comfortable sending passages to a provider |
| 4   | **How to evaluate curriculum quality** (ADR-025)                 | Layered: hard gates, component metrics on an openly licensed golden set (with human-written Key Terms), your labels for alignment/prerequisites/disagreements (~3–4 h), blind comparison against a RAG baseline, n = 1 pre/post test                          | Without your labels, alignment and prerequisite quality can only be judged by a model, which is the weakness the reference documented                                                     |
| 5   | **Hosted judge on the open-licensed golden set only**            | **Yes**: a stronger, different-family judge for golden-set runs; never on your books                                                                                                                                                                          | Local judge only: free and private, but absolute scores are less credible                                                                                                                 |
| 6   | **Lesson writing timing** (ADR-017)                              | **First module upfront, rest in background, on-demand priority**                                                                                                                                                                                              | All upfront: +1–2 h before the first lesson                                                                                                                                               |
| 7   | **Owner-password PDFs** (ADR-024)                                | Process PDFs that open without a password; reject ones that need a password; never remove protection                                                                                                                                                          | Stricter: reject any PDF with permission flags (some of your books may be refused)                                                                                                        |
| 8   | **Auth timing** (ADR-026)                                        | Seeded dev user until Phase 6                                                                                                                                                                                                                                 | Real auth first delays the pipeline by a few days                                                                                                                                         |
| 9   | **Project name and location**                                    | **Resolved:** "Source Learning Platform", repository `jeffrey-almanzar/source-learning-platform`, folder `~/Desktop/projects/source-learning-platform`                                                                                                        | —                                                                                                                                                                                         |
| 10  | **Phase order: Ask before or after practice**                    | Practice and spaced repetition (Phase 7) before Ask (Phase 8): practice is the core learning loop; Ask is largely a port of the reference                                                                                                                     | Ask first gives a useful tool sooner and an early check on retrieval quality                                                                                                              |

### Questions only you can answer (answered 2026-11-29)

- **Born-digital, scanned, or a mix?** **A mix.** OCR is in scope from the first parsing phase, not an edge case: Spike C (OCR) and the per-page text-layer check in `probe` (ARCHITECTURE §5.1) are required, and the parser bake-off page set must include scanned pages from your own books, not only from public-domain scans.
- **Languages?** **English.** Full-text search uses the `english` configuration by default (the per-source `language` column stays, so other languages remain possible). The English-only golden set (OpenStax) matches, and model checks run on English text only.
- **Sample pages for the parser bake-off?** **Yes**: you'll provide a book. It goes in `data/private/` (gitignored). Its pages and parser outputs stay local; only aggregate numbers are committed (ADR-024). Pages are sampled to cover the stratified page types in EVALUATION §2.

---

## ADR-029: Phase 2 implementation decisions

Decisions made while building ingestion ([phases/PHASE_2_INGESTION.md](phases/PHASE_2_INGESTION.md)). Each came from a measured problem or a simpler option.

1. **pdfium (pypdfium2) for PDF inspection**, not PyMuPDF (AGPL). Docling already depends on pdfium, so it adds nothing.
2. **Stage names are text validated against `pipeline.json` per job type**, not one Postgres enum: the three job types have different stage lists, and an enum would need a migration for every new stage.
3. **Parse checkpoints are page batches (25 pages) in the job's scratch directory.** A `kill -9` after 8 of 29 batches resumed with all 8 reused. A redelivery to a different host would re-parse; acceptable on one machine, revisited for the cloud.
4. **Printed page labels are derived from the page numbers in running headers and footers** (the dominant offset between printed number and page position) when the PDF has no labels; both OpenStax books have none.
5. **Text and list items split by a page break are joined when the first part stops mid-sentence and the next page resumes in lowercase**, in addition to the joins Docling makes itself (which are split by character span and rejoined with one box per page).
6. **Text with no text-layer characters under its box is marked OCR**, even on a page that has a text layer (titles drawn as images).
7. **Sources are added through a space**; the same file (SHA-256 per user) is attached, never uploaded or processed again (ADR-023). A wrong declared checksum is corrected by `probe`.
8. **Sections come from PDF bookmarks** (page and y of each destination) when present; Docling missed headings such as "1.7 Ethical Marketing" in Phase 1, so its labels are only the fallback.

## ADR-030: Phase 3 implementation decisions

Decisions made while building extraction ([phases/PHASE_3_EXTRACTION.md](phases/PHASE_3_EXTRACTION.md)).

1. **Every field of the extraction schema is required** (nullable where "none" is a real answer). With schema-constrained decoding, a field with a default is optional, and Qwen3 8B left it out: in the first recorded run every claim came back without `concepts` and every concept without `definition`, so no claim could be linked to a concept. Prompt version `extract-2`.
2. **End-of-chapter apparatus is not extracted**: Key Terms, summaries, chapter outlines, review, discussion and case questions, suggested resources. It restates the chapter (duplicate claims) or asks the reader questions, and the Key Terms lists are the reference the evaluation scores against, so extracting them would leak the answers.
3. **Short OCR text on a page that has a text layer is skipped** (fewer than 8 words): text inside illustrations, such as the adverts in the 1920 scan (Phase 2 follow-up).
4. **A concept's definition becomes a `definition` claim**, cited and support-checked like any claim, instead of a free-text field on the concept.
5. **A citation of a heading alone is moved to the paragraph under it** (Spike B: 13 of 100 claims cited only a heading).
6. **The support check runs after all extraction calls**, with the embedding model, once the 8B is unloaded (one model at a time, ADR-008). Supported (cosine ≥ 0.6 and word overlap ≥ 0.3) keeps `stated`; weak becomes `interpretation`; unrelated (cosine < 0.35 or overlap < 0.1) is dropped.
7. **`extract` persists claims; concept mentions go to an artifact** (`mentions.json`) that `merge_in_book` reads. Claims are the durable, cited unit; mentions are an intermediate.
8. **A unit whose output never validates is salvaged** from the last schema-valid answer (valid citations kept). Over 20% of units with no usable output fails the stage; a retry re-runs only those units, because the rest are cached.
9. **`llm_calls` rows are written outside the stage transaction**, so failed attempts are logged too.
10. **Prerequisite edges point from the prerequisite to the concept that needs it; `part_of` from the part to the whole.**
11. **Scans that carry someone else's OCR layer are OCR'd again**: a page with a full-page image and only invisible text (pdfium render mode 3) is parsed with Docling's full-page OCR. Detected on 388 of 398 pages of the 1920 scan and on no page of the born-digital books. On the three ground-truth pages, word accuracy went from 0.987 to 0.993 at the same speed (1.3 s/page); `evals/results/parsing/2026-12-01-reocr.json`.
12. **The whole source job runs in CI on recorded model responses** (`tests/fixtures/llm/source-pipeline.json`, re-recorded with `LP_RECORD_LLM=1`); failure scenarios (broken JSON, citations outside the unit, Ollama going away mid-stage) use a scripted backend.
13. **Every PDFium call takes Docling's PDFium lock** (`docling.utils.locks.pypdfium2_lock`). PDFium is not thread-safe and the I/O queue runs two stages at once: one book's `probe` next to another's `parse` crashed the worker with SIGBUS (twice, in the Phase 3 runs). Phase 2 never processed two books at the same moment.
