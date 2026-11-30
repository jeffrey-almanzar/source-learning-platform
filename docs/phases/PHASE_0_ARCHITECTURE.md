# Phase 0: Architecture and documentation

Status: **Done and approved** (2026-11-29), with all recommended defaults.

## What was done

1. Read the reference project ([Video Intelligence Platform](https://github.com/jeffrey-almanzar/video-Intelligence-platform)): README, ARCHITECTURE, TECHNICAL_DECISIONS, ROADMAP, DATABASE_SCHEMA, BENCHMARKS and the phase notes. The reference was cloned into a temporary folder and not modified.
2. Wrote the Phase 0 documents:

| Document                                         | Covers                                                                                                                                  |
| ------------------------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------- |
| [README](../../README.md)                        | What the product is, architecture at a glance, documentation map                                                                        |
| [ARCHITECTURE](../ARCHITECTURE.md)               | Product and learning design, services, ingestion and parsing, pipelines, failure handling, AI design, API, privacy                      |
| [CURRICULUM_DESIGN](../CURRICULUM_DESIGN.md)     | The core problem: approaches considered, the knowledge/teaching split, every stage, planning, lessons, the citation model, cost, limits |
| [EVALUATION](../EVALUATION.md)                   | Parser bake-off metrics, golden set, component metrics, baseline comparison, goal fit, learning outcome, judges                         |
| [TECHNICAL_DECISIONS](../TECHNICAL_DECISIONS.md) | 28 ADRs and the open decisions with recommendations                                                                                     |
| [DATABASE_SCHEMA](../DATABASE_SCHEMA.md)         | DDL, citation integrity, learner state, roles, tables by phase                                                                          |
| [ROADMAP](../ROADMAP.md)                         | Phases 1–9 with exit criteria, risks, open decisions                                                                                    |

## What was reused from the reference, and what is new

| Reused (pattern proven there)                                                                                    | New in this project                                                                                                      |
| ---------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------ |
| Next.js + NestJS modular monolith + Python AI service; BullMQ across languages; Postgres + pgvector; S3; Compose | Three job types (source, curriculum, lesson) with priorities                                                             |
| Idempotent, retryable stages; reconciler; SSE progress; content-addressed LLM cache; replay backend              | Layout-aware PDF parsing and OCR, chosen by measurement                                                                  |
| JSON Schema contracts                                                                                            | Lesson, synthesis and practice documents as shared contracts                                                             |
| ID-based citations validated by code                                                                             | Blocks with page labels and bounding boxes; citations through several derivation levels, backed by foreign keys          |
| Hybrid retrieval; grounded Q&A graph with a verify step; stated vs interpretation labels                         | Concept extraction, cross-book entity resolution, prerequisite DAG, goal-conditioned planning, a third "synthesis" label |
| Golden-set evaluations, committed results, measured benchmarks                                                   | Human-authored references from open textbooks; a RAG baseline the pipeline must beat; learner-outcome test               |
| —                                                                                                                | Learning state: FSRS spaced repetition, mastery per concept, state that survives regeneration                            |

## Not done in Phase 0 (by design)

- No application code, no repository initialisation, no model downloads.
- The parser comparison is **planned, not measured**: it needs real pages (your books and open textbooks) and runs in Phase 1 (Spike A). No parser is chosen yet.
- All time and quality numbers in the docs are **estimates**, marked as such, to be replaced by measurements.

## Exit criteria

| Criterion                                                                                  | Result                                  |
| ------------------------------------------------------------------------------------------ | --------------------------------------- |
| Docs cover ingestion, curriculum building, citations, learning features, evaluation, risks | ✅ Written                              |
| Open decisions listed with recommendations                                                 | ✅ TECHNICAL_DECISIONS § Open decisions |
| You approve the architecture and answer the open decisions                                 | ✅ Approved 2026-11-29                  |
