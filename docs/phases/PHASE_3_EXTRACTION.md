# Phase 3: Extraction (per source)

Status: **Done** (2026-12-03), on branch `phase-3-extraction`.

Each book now ends its source job as **cited claims** and **book concepts** with in-book relations. Every claim cites blocks of its own source version, and the publish gate refuses a book where one doesn't.

```
… embed ─▶ extract [lp-ml] ─────────────────────────▶ merge_in_book [lp-ml] ───────────────▶ finalize_source [lp-io]
           Qwen3 8B per analysis unit,                 names, plurals, acronyms (union-find);  hard gate: ≥ 1 claim, every
           running glossary, schema + citation         gray-zone pairs judged by Qwen3 4B;     claim cited inside its own
           validation, repair, salvage, cache;         salience, graph cap 250;                source version
           support check with embeddings               depends_on / part_of relations
```

---

## 1. What was built

**Schema** (migrations `0003`, `0004`): `claims` (unit and ordinal, type, `stated` / `interpretation`, support score, embedding), `claim_evidence`, `book_concepts` (salience, `in_graph`, mention count, first block, embedding), `book_concept_claims` (role = the claim's type), `book_concept_edges` (prerequisite and part_of, with origin and weight), and `llm_calls` (one row per model call: cache hit, tokens, latency, validation status, repairs). The AI service writes these tables; the API can only read them.

| Module / stage               | What it does                                                                                                                                                                                                                                                                                                |
| ---------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `lp_ai.grounding`            | Shared checks: citations must be inside the allowed blocks; a heading-only citation moves to the paragraph under it; support = embedding cosine + content-word overlap → supported (`stated`), weak (`interpretation`) or unrelated (dropped)                                                               |
| `lp_ai.extraction`           | `SectionExtraction` schema (every field required, ADR-030 §1), prompt `extract-2`, unit preparation (apparatus, figures and short OCR snippets excluded), validator, salvage                                                                                                                                |
| `extract` stage              | One call per analysis unit with a running glossary; up to 2 repair turns; a unit that never validates is salvaged from its last schema-valid answer; > 20% unusable units fails the stage (retryable: finished units are cached). Then the 8B is unloaded and the embedder checks support and embeds claims |
| `lp_ai.merging`              | Name normalisation and keys (acronyms), union-find grouping, gray-zone merge, salience, depends_on edges                                                                                                                                                                                                    |
| `merge_in_book` stage        | Groups mentions into book concepts, sends gray-zone pairs (cosine ≥ 0.85, no shared name) to Qwen3 4B in batches of 10, scores salience, keeps the top 250 in the graph, writes relations                                                                                                                   |
| `finalize_source`            | Gate extended: ≥ 1 claim, no claim without evidence, no evidence from another job                                                                                                                                                                                                                           |
| `scripts/eval_extraction.py` | Eval harness v1 (§4). `--private` writes metrics only                                                                                                                                                                                                                                                       |

Phase 2 follow-ups also landed: scans that carry someone else's OCR layer are re-OCR'd (0.987 → 0.993 word accuracy on the ground-truth pages, `evals/results/parsing/2026-12-01-reocr.json`), and short OCR text inside illustrations is no longer extracted.

**Tests:** 66 AI unit tests (grounding, extraction validator and salvage, merging with a property test that every mention lands in exactly one concept, the PDFium lock), 27 API tests, and 12 integration tests against real Postgres, Redis and S3 (2 also need a local Ollama and are skipped in CI). The whole source job runs in CI on **recorded Qwen3 responses** (replay); failure scenarios use a scripted model: broken JSON, citations outside the unit, a claim with no valid citation, Ollama going away mid-stage (resume from the cache), a redelivered `merge_in_book`.

## 2. Exit criteria

| Criterion                                                                                            | Result                                                                                    |
| ---------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------- |
| **Hard gate:** 100% of persisted claims have ≥ 1 evidence block inside their own source version      | ✅ Enforced by `finalize_source`; 0 violations in 3,171 claims across both books          |
| One golden book and one of your books extracted end to end                                           | ✅ _Principles of Marketing_ (707 pages) and your book (138 pages), both `ready`          |
| …surviving an Ollama restart and a worker `kill -9`                                                  | ✅ See §3. 0 duplicate claims afterwards on either book                                   |
| Concept recall, definition accuracy, support rate and time per book recorded; eval results committed | ✅ §4; `evals/results/extraction/2026-12-03-*.json` (your book's file holds metrics only) |

## 3. Interruptions survived (real runs, not tests)

| Interruption                                                 | What happened                                                                                                    | Recovery                                                                              |
| ------------------------------------------------------------ | ---------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------- |
| Worker `kill -9` during your book's extract (after 10 units) | BullMQ saw the lost lock and re-queued the stage                                                                 | 10 units replayed from the cache in 50 ms; nothing had been persisted before the kill |
| Worker stopped (SIGTERM) during the textbook's extract       | Stage returned to the queue                                                                                      | 10 units replayed from the cache                                                      |
| Ollama restarted while generating                            | 4 transport retries, then `MODEL_UNAVAILABLE` (retryable); next attempt started at once                          | 160 units replayed from the cache in ~1 s                                             |
| Mac slept; the storage container's clock lagged after waking | Every S3 call failed with `RequestTimeTooSkewed`; both jobs used their attempts and failed with `STORAGE_ERROR`  | `POST /v1/jobs/:id/retry` once the clocks agreed: 55 units replayed                   |
| Two books in `probe` / `parse` at the same time              | **The worker crashed with SIGBUS (twice)**: PDFium is not thread-safe and our helpers didn't take Docling's lock | Fixed (ADR-030 §13); both books then parsed side by side                              |

## 4. Measurements (M1 Pro 16 GB, Qwen3 8B extract, 4B adjudicate, 8B judge)

|                                                              |                    _Principles of Marketing_ |                 Your book |
| ------------------------------------------------------------ | -------------------------------------------: | ------------------------: |
| Pages / analysis units                                       |                                    707 / 263 |                  138 / 40 |
| Units sent to the model (skipped: empty or too little prose) |                                      254 (9) |                    38 (2) |
| Model time per unit                                          |                                         78 s |                      88 s |
| **Extraction time** (model calls only)                       |                                   **~5.5 h** |               **~56 min** |
| `merge_in_book`                                              |             98 s (186 gray pairs, 25 merged) | 12 s (15 pairs, 1 merged) |
| Schema failures / repaired units                             |                                        0 / 1 |                     0 / 0 |
| Claims (stated / interpretation)                             |                          2,774 (2,586 / 188) |            397 (313 / 84) |
| Dropped: unsupported / duplicate within a unit               |                                      35 / 67 |                   10 / 45 |
| Book concepts / in graph / relations                         |                            1,267 / 250 / 191 |             168 / 81 / 17 |
| Tokens in / out                                              | 183k / 135k (live calls of the last attempt) |                 62k / 45k |

**Evals** (`scripts/eval_extraction.py`, sample 40, judge Qwen3 8B):

| Metric                                                                             |                           _Principles of Marketing_ |                               Your book |
| ---------------------------------------------------------------------------------- | --------------------------------------------------: | --------------------------------------: |
| **Concept recall** vs the book's 741 Key Terms (exact, alias, or embedding ≥ 0.85) |                                            **0.85** |                      n/a (no Key Terms) |
| Recall among the 250 graph concepts (ceiling 250/741 = 0.34)                       |                                                0.29 |                                     n/a |
| **Definition accuracy** vs the Key Term definitions (same / partly / different)    | **0.40** strict, 0.875 same-or-partly (16 / 19 / 5) |                                     n/a |
| **Claim support** (independent judge)                                              |                  **0.975** (39 supported, 1 partly) | **0.925** (37, 2 partly, 1 unsupported) |
| …of claims marked `interpretation`                                                 |                                    1 of 1 supported |                        4 of 6 supported |
| **Duplicate rate** (book concept vs its nearest neighbour)                         |                                   **0.05** (2 / 40) |                            0.0 (0 / 40) |

## 5. Findings

1. **Claims are well grounded.** 97.5% and 92.5% of sampled claims are supported by the text they cite, and the support check's `stated` / `interpretation` split agrees with the judge in the direction you'd want (stated 97%, interpretation 67% on your book).
2. **The claim type `definition` is over-used.** 81% of the textbook's claims (2,254 of 2,774) are typed `definition`; in a hand-read sample of 14, only 5–6 were definitions. Types are not used downstream yet; Phase 4's prompt work should fix this before synthesis relies on them.
3. **The 8B model rarely fills a concept's `definition` field.** It writes the definition as a separate claim instead. So merge's strict `defined` flag (used in salience) is set for 91 of 1,267 textbook concepts and none of your book's, while 1,127 and 111 concepts have a linked claim typed `definition`. Counting those as definitions would import finding 2's noise; left for Phase 4.
4. **Strict definition accuracy is low (0.40), lenient is high (0.875):** the linked definition is usually a related statement about the term rather than its definition. Same root cause as 2 and 3.
5. **Recall is good overall, but the graph keeps only a third of the Key Terms**, by design (cap 250). Most misses are generic words the book bolds ("family", "risk", "profit", "seller"). About 5 of the 741 reference terms are garbled text from bold runs inside images, so recall is slightly understated.
6. **Extraction takes hours, not the Phase 0 estimate of about an hour per book.** The textbook has 263 analysis units, not the ~50 assumed for a 100k-token book. On this laptop a 700-page textbook is a 5–6 hour overnight job on 8B (about 2.2 hours on 4B, at Spike B's 32 s per unit).

## 6. Decisions made while building (ADR-030)

Thirteen decisions, recorded in TECHNICAL_DECISIONS.md: required schema fields; apparatus not extracted; short OCR snippets skipped; definitions become claims; heading citations redirected; support checked after the 8B is unloaded; mentions as an artifact; salvage and the 20% failure rule; `llm_calls` outside the stage transaction; edge directions; re-OCR of OCR'd scans; CI on recorded responses; the shared PDFium lock.

## 7. Caveats and follow-ups

- **Running for hours on a laptop:** the model server and worker must outlive the terminal session that started them, and the Mac must not sleep (`caffeinate`). After sleep, Docker's clock can lag the host's long enough to exhaust the stage's retries. A longer backoff for `STORAGE_ERROR` (minutes, not seconds) would have ridden it out; proposed for Phase 4.
- **Claim types and concept definitions** (findings 2–4): prompt and schema work in Phase 4, measured with this harness before and after.
- **The judges are Qwen3 8B**, the same family as the extractor; EVALUATION §7's spot checks against a stronger judge are still to do on a sample.
- **Your book has no Key Terms**, so its recall and definition accuracy have no reference; the Phase 4 labelling tool is where you'd add some.
- Only two books were extracted; _Entrepreneurship_ and the 1920 scan wait for Phase 4, which needs them anyway.
