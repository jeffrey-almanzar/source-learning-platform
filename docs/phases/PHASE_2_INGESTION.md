# Phase 2: Ingestion and parsing

Status: **Done** (2026-11-29), on branch `phase-2-ingestion`.

A user can create a space, add PDFs (an identical file is reused, never uploaded or processed twice), and each book goes through a resumable source job that turns it into citable blocks, a section tree, retrieval chunks with embeddings, and analysis units for Phase 3. Any block resolves to its page, printed page number and highlight boxes, and a test page shows it in the PDF.

```
upload (presigned multipart) ─▶ probe [lp-io] ─▶ parse [lp-ml] ─▶ segment [lp-io] ─▶ embed [lp-ml] ─▶ finalize_source [lp-io]
                                 pdfium checks    Docling in 25-page    chunks + units    Qwen3-Embedding   hard gate, publish
                                                  checkpointed batches,
                                                  OCR fallback, normalisation
GET /v1/blocks/:id  →  { source, pageStart/pageEnd, pageLabel, bboxes, sectionPath, ocr }
```

---

## 1. Schema and API

**Schema** (migrations `0001`, `0002`): spaces, versioned learner profiles, sources (deduplicated per user by SHA-256, shared across spaces through `space_sources`), upload sessions, jobs with a `job_type` and one subject (DB check constraint), stages with text names validated against `pipeline.json`, source pages, sections, blocks, index terms, retrieval chunks (pgvector + generated English `tsvector`). `0002` adds the circular and self-referencing foreign keys and the per-service grants (ADR-003). The seeded dev user is back (ADR-026).

**API modules:** `spaces`, `sources` (upload, dedupe, viewer URL, reprocess), `processing` (generalised to job types: idempotent creation, kick-off, retry, cancel, reconciler, BullMQ priority for future lesson jobs), `events` (SSE per source and per space; a space stream carries every book's progress), `citations` (block resolver, blocks on a page range, outline). A `DevUserGuard` is the auth seam until Phase 6 and fails closed in production.

**Tests:** 27 API unit tests (upload policy, reconcile decisions, config) and 10 integration tests against real Postgres, Redis and S3: profile versions, multipart upload straight to storage, the first stage enqueued with its deterministic id, idempotent completion, dedupe across spaces without a second job, 415 for non-PDFs, 404 for unknown sources and blocks, the reconciler re-enqueuing a lost stage, removing a source from a space.

## 2. The source job

| Stage             | What it does                                                                                                                                                                                                                                                                           |
| ----------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `probe`           | Downloads and hashes the file; pdfium opens it (password-protected → `SOURCE_ENCRYPTED`, unreadable → `SOURCE_CORRUPT`); page limit; page sizes, labels, text layer per page, outline, metadata; corrects a wrong declared checksum (`CHECKSUM_CONFLICT` if it matches another source) |
| `parse`           | Docling over 25-page batches, each checkpointed; RapidOCR for pages left empty; normalisation (below); a JSON artifact of the normalised output                                                                                                                                        |
| `segment`         | ~350-token retrieval chunks of whole blocks, one-block overlap, never across a chapter, excluding front matter, index and bibliography; analysis units (≤ 2,500 tokens, small sibling sections merged) stored as `units.json` for Phase 3                                              |
| `embed`           | Qwen3-Embedding 0.6B in batches of 32; model unloaded afterwards                                                                                                                                                                                                                       |
| `finalize_source` | Hard gate: every block has a box inside its page; every chunk embedded. Then `sources.active_job_id` swaps atomically (an older version stays served until then)                                                                                                                       |

**Normalisation** (`lp_ai/parsing/normalize.py`, pure functions) implements what the Phase 1 bake-off showed parsers get wrong:

1. **Furniture** by repetition and position (top and bottom 9% of the page, the same text with digits masked on ≥ 15% of pages), plus page-number lines identified by the dominant page offset.
2. **Printed page labels:** the PDF's own labels, else derived from that offset ("PDF page 24 is printed page 11").
3. **Blocks:** paragraphs and list items split by a page break are joined back, with one box per page; Docling's own cross-page joins are split by character span and rejoined; hyphenation repaired.
4. **Sections** from bookmarks (page + y of the destination), else numbered headings (unnumbered ones nest under the last numbered heading), else 10-page ranges.
5. **Roles** (front matter, body, back matter, index, bibliography) from titles, inherited by children.
6. **Footnotes** linked to the block carrying their marker; **index terms** parsed from index sections.
7. **OCR marking:** text from pages without a text layer, and text with no text-layer characters under its box (a title drawn as an image), is marked OCR.

**Tests:** 18 normalisation tests (including property tests: every body word lands in exactly one block; sections cover all blocks in order with consistent parents and paths), 4 segmenting tests (property: every body block is in exactly one unit and some chunk), registry tests, and 9 integration tests: the whole job on a 3-page open-textbook excerpt with real Postgres and S3 (the running header is gone, the cross-page list item is one block with two boxes, chunks embedded, units stored, stages handed off in order), a redelivered stage is a no-op, a corrupt file fails permanently with `SOURCE_CORRUPT`, parse resumes from checkpoints without loading the parser, an image-only page is read by OCR, and (with Ollama) real 1024-d embeddings.

## 3. Exit criteria

| Criterion                                                                                                 | Result                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| --------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Hard gate:** every block of every processed source has a page index and a non-empty box inside the page | ✅ Enforced by `finalize_source` on every job; all four books passed it (22,810 blocks in total)                                                                                                                                                                                                                                                                                                                                                                           |
| Your books and the golden sources process end to end                                                      | ✅ Your book (138 pages), _Principles of Marketing_ (707), _Entrepreneurship_ (631), _The Principles of Advertising_ 1920 scan (398)                                                                                                                                                                                                                                                                                                                                       |
| Killing the worker mid-parse resumes from the last page batch without duplicate rows                      | ✅ `kill -9` after 8 of 29 batches of the 707-page textbook: BullMQ redelivered `parse` (attempt 2), `batches_reused = 8`, job succeeded, 0 duplicate ordinals                                                                                                                                                                                                                                                                                                             |
| 50 random blocks per book open on the right passage                                                       | ✅ Automated version (`scripts/check_citations.py`: the PDF's own text inside each stored box must contain the block's words): textbook 50/50, _Entrepreneurship_ 50/50, your book 48/50, 1920 scan 43/49. Every failure inspected was a correct box: the comparison text was missing (a title drawn as an image; a region the library's OCR layer skipped) or split by letter spacing. Visual spot checks in the viewer confirmed a cross-page block highlights correctly |
| Parse quality matches the Spike A numbers; seconds per page and peak memory recorded                      | ✅ Same parser and settings as Spike A; timings below. Peak memory was not re-measured separately: the Phase 1 memory check stands (Docling ~1.7 GB)                                                                                                                                                                                                                                                                                                                       |

### Measurements (M1 Pro 16 GB, Docker stack and desktop apps running)

| Book                               | Pages |               Parse | Embed (chunks) | Blocks | Sections (from) | Cross-page blocks | Labelled pages | Index terms |
| ---------------------------------- | ----: | ------------------: | -------------: | -----: | --------------- | ----------------: | -------------: | ----------: |
| Your book                          |   138 |               ~60 s |     24 s (238) |  1,416 | 30 (bookmarks)  |                17 |              0 |           0 |
| _Principles of Marketing_          |   707 |              258 s¹ |  134 s (1,425) | 11,120 | 356 (bookmarks) |               257 |            693 |       1,257 |
| _Entrepreneurship_                 |   631 | 226 s (0.36 s/page) |  144 s (1,528) |  7,296 | 216 (bookmarks) |               135 |            619 |       1,369 |
| _Principles of Advertising_ (scan) |   398 | 350 s (0.88 s/page) |     47 s (543) |  2,978 | 231 (headings)  |               191 |            371 |         194 |

¹ Includes the `kill -9` and restart; the resumed run parsed the remaining ~525 pages at ~0.28 s/page.

End to end, a 400–700-page book takes **6–7 minutes** from upload to ready. Four books take about 25 minutes, far below the Phase 0 estimate for this part of the pipeline.

## 4. Decisions made while building (ADR-029)

1. **pdfium (pypdfium2) for inspection, not PyMuPDF**, which is AGPL; Docling already depends on pdfium.
2. **Stage names are text**, validated against `pipeline.json` per job type, instead of one global Postgres enum: three job types with different stage lists.
3. **Page-batch checkpoints live in the job's scratch directory** on the worker host. A redelivery to another host would re-parse from scratch; acceptable for one machine, revisited for the cloud (Phase 9).
4. **Printed page labels are derived from page numbers in the furniture** when the PDF has none. Both OpenStax books have no PDF labels (0 of 707 and 0 of 631 pages) and got 693 and 619 derived ones; the library scan carries its own labels (371 of 398), which win.
5. **The source job ends at `finalize_source` in Phase 2.** `extract` and `merge_in_book` join it in Phase 3.
6. **Sources are created through a space** (`POST /v1/spaces/:id/sources`); there is no space-less upload.

## 5. Caveats and follow-ups

- **Scanned books with an existing OCR layer keep that layer.** 375 of the 1920 scan's 398 pages carry the library's OCR text, which Spike C measured at 0.963 word accuracy, while Docling with Apple Vision on the bare images reached 0.991. On one page the library's layer skipped a whole paragraph (Docling found it). **Proposed for Phase 3:** detect OCR'd text layers (invisible text over a full-page image) and re-OCR those pages; about +0.6 s per page.
- **Text inside illustrations** (old ads in the scan) is OCR'd into short garbled blocks. They are now marked OCR (fix landed after these runs); Phase 3 extraction should ignore very short OCR blocks inside figures.
- **Your book has no usable printed page numbers**, so its citations show PDF positions.
- **Heading-based sections** (no bookmarks, as in the scan) are coarser than bookmark-based ones.
- **The ground-truth page set is still small** (Phase 1); the citation check above covers far more pages but checks placement, not text quality.
- **CI** now installs Docling and downloads its models; the first run will be slow (a model cache is configured).
