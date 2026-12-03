# Roadmap

Status: **Approved** (2026-11-29). Each phase ends with **exit criteria you can verify**: a demo, a test suite, or a measurement. A phase is done when its exit criteria pass, not when the code exists. Each phase gets a note in [phases/](phases/) with what was built, decisions, measurements and follow-ups, as in the reference.

**Guiding rules**

- Make it work end to end on **small open-licensed sources first** (a few chapters), then on full books, then on four books at once.
- **Measure before building**: golden data and baselines come before the system they judge (EVALUATION §1).
- Exit criteria come in three kinds: **hard gates** (deterministic, must be 100%), **comparisons** (must beat a baseline), and **reported metrics** (recorded honestly, no target invented before we have a first measurement).

```mermaid
flowchart LR
  P0[0 Docs] --> P1[1 Foundation + spikes] --> P2[2 Ingestion + parsing] --> P3[3 Extraction] --> P4[4 Cross-source graph] --> P5[5 Curriculum + lessons<br/>vs baseline] --> P6[6 Learning UI] --> P7[7 Practice + progress] --> P8[8 Ask] --> P9[9 Production + hosted path]
```

---

## Phase 0: Architecture and documentation ✅ (approved 2026-11-29)

- README, ARCHITECTURE, CURRICULUM_DESIGN, EVALUATION, TECHNICAL_DECISIONS, DATABASE_SCHEMA, ROADMAP, phase note.
- **Exit:** you approve the architecture and answer the open decisions (TECHNICAL_DECISIONS § Open decisions).

---

## Phase 1: Foundation and spikes ✅ (completed 2026-11-29)

Progress and results: [phases/PHASE_1_FOUNDATION.md](phases/PHASE_1_FOUNDATION.md).

**What:** the skeleton, ported from the reference, plus spikes that settle the three biggest unknowns: which parser, which models, how fast OCR is.

| Deliverable           | Detail                                                                                                                                                                                                                                                                                                          |
| --------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Repo scaffolding      | pnpm workspace (`apps/web`, `apps/api`), `services/ai` (uv, Python 3.12), `packages/contracts`, `Makefile`, `.env.example`, `.gitignore` covering local data folders, CI                                                                                                                                        |
| Ported infrastructure | Compose (Postgres + pgvector, Redis, SeaweedFS), health endpoints, config validation, logging, OTel, LLM client (Ollama, replay, cache) with per-task model routing; the reference's queue spike re-run green. The stage runner and reconciler move to Phase 2, where the job tables they depend on are created |
| Golden sources        | Download the open-licensed textbooks (EVALUATION §3.1) from their publishers; record licences and attribution in `evals/golden/SOURCES.md`                                                                                                                                                                      |
| **Spike A: parsers**  | Docling, Marker, Unstructured, PyMuPDF4LLM on the ~60-page stratified set; ground truth for the open-licensed half committed; metrics per EVALUATION §2                                                                                                                                                         |
| **Spike B: models**   | Current Ollama candidates (Qwen3 4B/8B and newer 4B–12B models) on `SectionExtraction` (10 open-textbook sections) and lesson writing (3 evidence packs): schema validity, citation validity, support, tok/s, peak memory                                                                                       |
| **Spike C: OCR**      | Apple Vision (`ocrmac`), RapidOCR, Tesseract and Qwen3-VL 4B on clean and degraded scanned pages: accuracy and seconds per page. **Required**: your books are a mix of born-digital and scanned, so scanned pages from your own books are part of the set                                                       |
| **Memory check**      | Peak memory with Docker + the winning parser loaded, then released, then Qwen3 8B at `num_ctx` 8192; confirms the one-model-at-a-time budget                                                                                                                                                                    |

**Failure scenarios:** missing env vars (fail fast), Postgres or Redis down (readiness red), Ollama not running (AI readiness degraded), parser crashes on a malformed page.

**Exit criteria**

- `make up && make ai` brings up the stack from a clean clone using only the README; both readiness endpoints run real checks; CI green on a PR.
- Spike A, B and C results committed to `docs/BENCHMARKS.md` and `evals/results/`; ADR-008, ADR-010 and ADR-011 updated to Accepted (or Revised) with the measurements.

---

## Phase 2: Ingestion and parsing ✅ (completed 2026-11-29)

Details, measurements and exit-criteria results: [phases/PHASE_2_INGESTION.md](phases/PHASE_2_INGESTION.md).

**What:** upload a book, parse it reliably into blocks and sections, and resolve any block to a page and a highlighted region.

| Deliverable        | Detail                                                                                                                                                                           |
| ------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Schema             | Phase 2 tables (DATABASE_SCHEMA §6); DB roles                                                                                                                                    |
| Spaces and sources | Create space, add source (upload or reuse by checksum), learner profile (stored; used in Phase 5)                                                                                |
| Upload             | Ported presigned multipart flow; PDF size/MIME allowlist                                                                                                                         |
| Source job         | `probe` (validation, encryption, text-layer check, page labels, outline) → `parse` (chosen parser, OCR branch, page-batch checkpoints) → `segment` → `embed` → `finalize_source` |
| Normalisation      | Blocks and sections, furniture removal, footnote linking, cross-page paragraph joining, front/back matter tagging, index terms (ARCHITECTURE §5.4); property tests               |
| Contracts          | Stage job and progress events with `job_type` (ADR-019)                                                                                                                          |
| Citation resolver  | `GET /v1/citations/:id` (block → source, page label, page index, bboxes); a bare test page that renders the PDF with pdf.js and highlights a block                               |
| Error taxonomy     | `SOURCE_ENCRYPTED`, `SOURCE_CORRUPT`, `SOURCE_TOO_LARGE`, `NO_TEXT`, `PARSE_PARTIAL`, `STORAGE_ERROR`, …                                                                         |

**Failure scenarios:** password-protected PDF; a renamed non-PDF; a page that crashes the parser; a fully scanned book; a book with no outline; worker `kill -9` at page 300; the same book uploaded twice; Redis restart mid-job.

**Exit criteria**

- **Hard gate:** every block of every processed golden source has a page index and a non-empty bbox inside the page.
- Your four books (or as many as you choose) and the golden sources process end to end; killing the worker mid-parse resumes from the last page batch without duplicate rows.
- A sample of 50 random blocks per book, opened in the test viewer, shows the highlight on the right passage (manual check; result recorded).
- Parse quality on the golden pages matches the Spike A winner's numbers (no regression from our normalisation); seconds per page and peak memory recorded.

---

## Phase 3: Extraction (per source) ✅ (completed 2026-12-03)

**What:** turn each book into claims and book concepts, every claim cited.

| Deliverable      | Detail                                                                                                                                 |
| ---------------- | -------------------------------------------------------------------------------------------------------------------------------------- |
| `extract` stage  | LangGraph per analysis unit: running glossary, `SectionExtraction` schema, validation, salvage, repair, cache (CURRICULUM_DESIGN §4.3) |
| Grounding module | Shared citation validation and support checks (CURRICULUM_DESIGN §7.3)                                                                 |
| `merge_in_book`  | Normalisation, union-find grouping, gray-zone adjudication, salience, in-book relations                                                |
| Eval harness v1  | Concept recall against OpenStax Key Terms, definition accuracy, claim support rate, duplicate-rate sample                              |
| Snapshot tests   | Whole stage on an open-textbook chapter with recorded responses (replay)                                                               |

**Failure scenarios:** invalid JSON; cited blocks outside the unit; a claim with no valid citation; Ollama restart mid-stage (resume from cache); a section that is all tables; front matter mistakenly sent to extraction.

**Exit criteria**

- **Hard gate:** 100% of persisted claims have ≥ 1 evidence block inside their own source version.
- One full book (golden) and one of your books extracted end to end, surviving an Ollama restart and a worker `kill -9`.
- Concept recall, definition accuracy, support rate and time per book recorded; the eval results committed.

---

## Phase 4: Cross-source knowledge graph

**What:** merge concepts across books, connect them, and synthesise what the books say.

| Deliverable             | Detail                                                                                                                                      |
| ----------------------- | ------------------------------------------------------------------------------------------------------------------------------------------- |
| Labelling tool + labels | You label alignment pairs, prerequisite pairs and disagreement cases **before** tuning (EVALUATION §3.2)                                    |
| `align`                 | Blocking, auto-merge/reject, batched adjudication, constrained clustering, stable `space_concepts`, incremental alignment for added sources |
| `relate`                | Four prerequisite signals, typed edges, cycle breaking, DAG validation                                                                      |
| `synthesize`            | Per-concept perspectives with conditions; synthesis checks                                                                                  |
| Eval harness v2         | Alignment pairwise/B-cubed F1, prerequisite precision/recall, disagreement precision/recall                                                 |

**Failure scenarios:** two books using one name for different ideas; one idea under two names; a cycle of prerequisites; a concept in only one book (no synthesis); adding a fifth book to an existing graph (IDs stay stable).

**Exit criteria**

- **Hard gates:** the prerequisite graph is acyclic; every consensus point cites ≥ 2 books; every disagreement cites both sides; adding a source keeps existing `space_concepts` IDs for unchanged concepts (test).
- Alignment F1, prerequisite agreement and disagreement precision recorded against your labels and committed.
- A graph of the golden marketing space and of your marketing space can be inspected (a JSON export and a quick graph render are enough here).

---

## Phase 5: Curriculum and lessons, against a baseline

**What:** the teaching layer, and the proof that the graph pipeline is worth it.

| Deliverable            | Detail                                                                                                          |
| ---------------------- | --------------------------------------------------------------------------------------------------------------- |
| Baseline (built first) | TOC-merge syllabus + RAG lessons, same lesson schema and verification (`strategy = baseline_rag`)               |
| `plan`                 | Relevance, selection, modules, ordering, packing, naming, validation; plan edits as constraints                 |
| Lesson graph           | Evidence packs, draft, citation validation, grounding, repair, downgrade; just-in-time scheduling with priority |
| Practice generation    | Cards, MCQs (sibling distractors), short answers, exercises, with checks                                        |
| Minimal lesson reader  | A plain page to read a lesson with clickable citations (enough to judge quality; the real UI is Phase 6)        |
| Eval harness v3        | Comparative judgments (blind you + judge), goal fit with 3 profiles, lesson metrics                             |

**Failure scenarios:** a profile that matches nothing in the sources; a time budget too small for the prerequisites; a lesson whose evidence pack is nearly empty; a plan edit that creates a prerequisite violation; changing the goal (re-plan without re-extraction).

**Exit criteria**

- **Hard gates:** every published citation resolves to a page and region (SQL gate); no lesson precedes its prerequisites; every selected concept is taught exactly once.
- **Comparison:** the graph pipeline beats the baseline on your blind preference and on ≥ 2 structural metrics, with citation support no worse (EVALUATION §5.1). If not, the phase stays open.
- Goal fit: two profiles on the same sources produce measurably different plans, and you can tell which is which.
- A goal change on an existing space re-plans in minutes (measured), with no extraction calls.

---

## Phase 6: Learning UI and auth

**What:** the product a non-technical user can use.

| Deliverable       | Detail                                                                                                                   |
| ----------------- | ------------------------------------------------------------------------------------------------------------------------ |
| Auth              | Real accounts, ported from the reference                                                                                 |
| Spaces and upload | Create space, drag-and-drop upload with resume, goal form, processing view with per-book progress (SSE)                  |
| Plan view         | Modules, lessons, readiness, why-included reasons; edit plan                                                             |
| Lesson reader     | Lesson parts with grounding labels; citations open the PDF viewer at the highlighted passage                             |
| Atlas             | Concept pages: definitions per book, perspectives, related concepts, lessons                                             |
| Concept map       | Module overview and concept neighbourhood (prerequisites directed), using a graph layout library (decided in this phase) |
| Quality           | Keyboard navigation, axe-core scans, Playwright happy path with a stubbed AI backend (replay), as in the reference       |

**Exit criteria:** a non-technical user can create a space, upload books, set a goal, follow progress, read a lesson, click a citation and land on the highlighted passage in the book, and browse the Atlas and map. The Playwright E2E test passes in CI with models stubbed.

---

## Phase 7: Practice, spaced repetition and progress

| Deliverable       | Detail                                                                                         |
| ----------------- | ---------------------------------------------------------------------------------------------- |
| Checks in lessons | Retrieval questions with immediate feedback and the cited passage                              |
| Cards + FSRS      | Cards from practice items, `ts-fsrs` scheduling, review queue interleaved, edit/suspend/report |
| Exercises         | Apply-it answers with AI feedback (labelled interpretation)                                    |
| Placement check   | Optional, ~10 questions; marks concepts known or to review; feeds the planner                  |
| Progress          | Mastery per concept, module completion, retention forecast; colour on the map                  |
| Rebuild safety    | Progress, cards and FSRS states survive a curriculum rebuild (ADR-022)                         |

**Exit criteria:** domain unit tests for scheduling and mastery; an integration test that rebuilds a curriculum and keeps cards, review history and progress; a two-week self-use period started with the pre-test taken (EVALUATION §6).

---

## Phase 8: Ask

| Deliverable   | Detail                                                                                                          |
| ------------- | --------------------------------------------------------------------------------------------------------------- |
| Golden QA set | Written **before** building: factual, cross-book, disagreement and unanswerable questions over the golden space |
| Ask graph     | Ported from the reference, adapted to blocks, lesson scoping, cross-book attribution                            |
| UI            | Chat panel in lessons and at space level; grounding labels; citations into the viewer                           |

**Exit criteria:** Recall@k, MRR, answer correctness, faithfulness and refusal accuracy committed; all unanswerable questions refused or labelled "Not covered"; every citation resolves.

---

## Phase 9: Production readiness and the hosted path

| Area          | Deliverables                                                                                                                                             |
| ------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Hosted models | Anthropic and OpenAI-compatible backends in the routing table; per-space opt-in UI; a measured comparison of local vs hosted synthesis on the golden set |
| EPUB          | Second source format (ADR-009)                                                                                                                           |
| Cloud         | IaC and deployment as in the reference's Phase 7, with inference via hosted API (no GPU fleet) as the default cloud option                               |
| Hardening     | Threat model, data deletion test (a removed source leaves no derived rows or cache entries), backups, dashboards, runbook                                |

**Exit criteria:** deploy to a staging environment, process a golden space there end to end, and pass the deletion test.

---

## Backlog (future)

Video sources from the reference platform (via block locators), cross-space search, export (Markdown, Anki deck), FSRS parameter fitting on your review history, reranker if retrieval is the bottleneck, multilingual golden set, mobile-friendly review.

---

## Risks

| #   | Risk                                                                           | Impact                                 | Likelihood      | Mitigation                                                                                                                               |
| --- | ------------------------------------------------------------------------------ | -------------------------------------- | --------------- | ---------------------------------------------------------------------------------------------------------------------------------------- |
| R1  | **Parsing quality on real books** (columns, footnotes, sidebars, scans)        | Garbage claims, broken citations       | High            | Measured bake-off (Phase 1); our own normalisation layer; per-page fallbacks; hard gate on bbox provenance                               |
| R2  | **16 GB memory pressure** (Docker + layout models + LLM + browser)             | Swapping, OOM, very slow runs          | High            | One model at a time; models released after each stage; page-batch size configurable; peak memory measured per stage                      |
| R3  | **Processing time**: hours for four books locally                              | Slow feedback, frustration             | Certain         | Develop on chapters; LLM cache; resumable stages; first-module-first lesson writing; honest progress estimates; hosted opt-in            |
| R4  | **Cross-book alignment errors** (over-merging or under-merging)                | Confusing lessons, duplicated concepts | High            | Entity-resolution pipeline with a gray zone; broader/narrower kept separate; measured against your labels                                |
| R5  | **Small models and synthesis**: false disagreements, shallow consensus         | Misleading "what the sources say"      | High            | Conditions field; side-by-side claims; synthesis label; measured precision; hosted synthesis as an option                                |
| R6  | **Prerequisite edges are subjective**                                          | Odd ordering                           | Medium          | Four combined signals; code-enforced DAG; learner can edit the plan                                                                      |
| R7  | **Hallucinated or misattributed claims**                                       | Loss of trust                          | Medium          | Code-assigned IDs; FK-backed citations; support checks at every stage; three labels; hard gates                                          |
| R8  | **The graph pipeline doesn't beat the RAG baseline**                           | Months of complexity for nothing       | Medium          | Baseline built first; Phase 5 gate; components measured from Phase 3, so the weak stage is visible early                                 |
| R9  | **Learner state lost on regeneration**                                         | Lost progress, distrust                | Medium          | Stable `space_concepts`, card content hashes, rebuild tests (ADR-022)                                                                    |
| R10 | **Copyright / privacy leakage** (book text in the repo, logs, or a hosted API) | Legal and trust problem                | Medium          | ADR-024 rules; no fixtures from your books; log hygiene test; hosted off by default; deletion test                                       |
| R11 | **Evaluation labels and judge bias**                                           | Numbers that flatter the system        | Medium          | Human-authored references (Key Terms, indexes); your labels sampled before tuning; optional hosted judge on open data; judge spot checks |
| R12 | **Ollama silent context truncation**                                           | Quietly degraded outputs               | High if ignored | Explicit `num_ctx`; token budget asserted before each call (inherited)                                                                   |
| R13 | **Scope creep** (the vision is big)                                            | Never finishing                        | High            | Phase gates; backlog; Ask and EPUB deliberately late                                                                                     |
| R14 | **Model landscape changes** during the project                                 | Rework of prompts                      | Medium          | Routing table; versioned prompts; golden set makes swaps measurable                                                                      |
| R15 | **Licence constraints of a parser** (e.g. GPL, model weights terms)            | Blocks a future hosted product         | Low–Medium      | Recorded in ADR-010; parser behind an interface                                                                                          |

---

## Open decisions (resolved 2026-11-29: all recommendations accepted)

The full list with trade-offs is in [TECHNICAL_DECISIONS § Open decisions](TECHNICAL_DECISIONS.md#open-decisions). In short:

1. New repo, porting from the reference (recommended), or extend the reference?
2. PDF first, EPUB later (recommended)?
3. Models: Qwen3 4B / 8B / Embedding 0.6B, Apple Vision OCR, Qwen3-VL for figures, re-checked in Phase 1; all local by default (recommended)?
4. Layered curriculum evaluation, including ~3–4 hours of your labelling (recommended)?
5. Hosted judge on the open-licensed golden set only (recommended)?
6. First module upfront, other lessons in the background (recommended)?
7. Process PDFs that open without a password; reject ones that need one (recommended)?
8. Seeded dev user until Phase 6 (recommended)?
9. Working name and location.
10. Practice before Ask (recommended)?

Answered 2026-11-29: your books are a **mix** of born-digital and scanned (OCR is core, not optional), in **English**, and you'll provide a book for the parser bake-off (kept in the gitignored `data/private/`).
