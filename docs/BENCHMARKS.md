# Benchmarks & Spike Results

Measured numbers only. Each entry records the machine, the date and how to reproduce it. Estimates belong in the ADRs, not here.

**Machine:** MacBook Pro, Apple M1 Pro, 16 GB unified memory. Docker Desktop running the Phase 1 stack (VM: 8 GB), Ollama running natively with no model loaded during the parser runs. Measured 2026-11-29 with normal desktop apps open.

---

## Spike A: PDF parsers (ADR-010)

**Reproduce:** `spikes/parsers/` ([README](../spikes/parsers/README.md)): `./run_all.sh spike-output/run2`, then `uv run python score.py spike-output/run2 --private`.

**Versions:** Docling 2.154 (layout + TableFormer, Apple Vision OCR via `OcrMacOptions`), Marker 2.2.1 (Surya 0.24), Unstructured 0.27.38 (`hi_res`, tables inferred, Tesseract OCR), PyMuPDF4LLM 2.2. Marker and Unstructured run in their own environments because their torch and transformers pins clash with Docling's.

**Page set: 15 pages with hand-made ground truth, 18 page inputs.** Fewer than the ~60 planned in EVALUATION §2, because each page is labelled by hand; treat differences of a few points as noise.

| Group                    | Pages                                                                                                                                                             | Ground truth                                                       |
| ------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------ |
| Textbook (born-digital)  | 7 pages of OpenStax _Principles of Marketing_: chapter opener, tables, sidebars, quiz lists, equation images                                                      | Text layer, labelled by region and order (`evals/golden/parsing/`) |
| Index page               | 1 three-column back-of-book index page                                                                                                                            | Same                                                               |
| Scan                     | 3 pages of a 1920 library scan, tested **as distributed** (with the library's OCR layer) and **image-only** (text layer removed, so each parser does its own OCR) | Typed by hand from the page images                                 |
| Your book (born-digital) | 3 prose pages with drop caps, epigraphs, running headers                                                                                                          | Text layer, labelled (`evals/private/`, gitignored)                |
| Handwriting              | 1 photographed page of handwritten notes from your book                                                                                                           | Typed by hand                                                      |

Each quality page is parsed as its own one-page PDF. An earlier run put non-adjacent pages into one PDF, and Docling (correctly) joined paragraphs across the page breaks, which made unrelated pages look merged. Speed and memory are measured separately on **20 consecutive pages per book, after a warm-up conversion** (model loading not counted).

### Quality (means per group)

`text` = 1 − word edit distance; `order` = Kendall's tau of body regions; `leak` = share of running headers, footers and page numbers that ended up in body text (lower is better); `tables` = cell F1; `prov` = share of items with a page bounding box.

| Group (pages)            | Parser       |      text | order |  leak | headings F1 |    tables | prov |
| ------------------------ | ------------ | --------: | ----: | ----: | ----------: | --------: | ---: |
| Textbook (7)             | Docling      |     0.961 | 0.984 | 0.167 |       0.746 | **1.000** |  1.0 |
|                          | Marker       |     0.969 | 1.000 | 0.167 |       0.698 |     0.852 |  1.0 |
|                          | Unstructured |     0.969 | 0.968 | 0.333 |       0.786 |     0.651 |  1.0 |
|                          | PyMuPDF4LLM  |     0.956 | 0.986 | 1.000 |       0.690 |     0.667 |  0.0 |
| Your book (3)            | Docling      |     0.983 | 1.000 | 1.000 |       0.667 |         – |  1.0 |
|                          | Marker       |     0.988 | 1.000 | 0.000 |       0.334 |         – |  1.0 |
|                          | Unstructured |     0.999 | 1.000 | 0.000 |       1.000 |         – |  1.0 |
|                          | PyMuPDF4LLM  |     0.980 | 1.000 | 1.000 |       0.500 |         – |  0.0 |
| Scan, as distributed (3) | Docling      |     0.987 | 1.000 | 0.167 |           – |         – |  1.0 |
|                          | Marker       |     0.998 | 1.000 | 0.167 |           – |         – |  1.0 |
|                          | Unstructured |     0.889 | 1.000 | 0.833 |           – |         – |  1.0 |
|                          | PyMuPDF4LLM  |     0.762 | 1.000 | 1.000 |           – |         – |  0.0 |
| Scan, image-only (3)     | Docling      |     0.991 | 1.000 | 0.167 |           – |         – |  1.0 |
|                          | Marker       |     0.998 | 1.000 | 0.167 |           – |         – |  1.0 |
|                          | Unstructured |     0.942 | 1.000 | 1.000 |           – |         – |  1.0 |
|                          | PyMuPDF4LLM  |     0.736 | 1.000 | 0.667 |           – |         – |  0.0 |
| Handwriting (1)          | Docling      |     0.000 |     – |     – |           – |         – |    – |
|                          | Marker       | **0.732** |     – |     – |           – |         – |  1.0 |
|                          | Unstructured |     0.000 |     – |     – |           – |         – |    – |
|                          | PyMuPDF4LLM  |     0.079 |     – |     – |           – |         – |  0.0 |
| Index page (1)           | Docling      |     0.035 |     – |     – |           – |         – |  1.0 |
|                          | Marker       |     0.121 |     – |     – |           – |         – |  1.0 |
|                          | Unstructured |     0.484 | 0.333 |     – |           – |         – |  1.0 |
|                          | PyMuPDF4LLM  |     0.621 | 1.000 |     – |           – |         – |  0.0 |

### Speed and memory (20 consecutive pages, after warm-up)

| Parser       | Textbook s/page | Your book s/page | Scan s/page | Scan image-only s/page | Peak RSS |
| ------------ | --------------: | ---------------: | ----------: | ---------------------: | -------: |
| Docling      |        **0.21** |         **0.21** |        0.81 |                   0.75 |   1.6 GB |
| Marker       |            0.43 |             0.43 |        0.60 |               **0.44** |   1.5 GB |
| Unstructured |            2.82 |             2.54 |        2.57 |                   2.56 |   2.1 GB |
| PyMuPDF4LLM  |            0.40 |             0.33 |        0.50 |                   1.17 |   1.6 GB |

At Docling's measured rate, a 400-page born-digital book parses in about 1.5 minutes and a 400-page scan in about 5 minutes. The CURRICULUM_DESIGN §8 estimate (30–60 minutes for four books) was far too pessimistic for this step.

### What the numbers say

1. **On prose, the three layout parsers are equivalent** (0.96–0.99 text accuracy, near-perfect reading order). The decision rests on the other columns.
2. **Tables: Docling wins** (cell F1 1.00 vs 0.85 Marker, 0.65 Unstructured).
3. **Speed: Docling is fastest on born-digital pages** (0.2 s/page). Unstructured is 6–13× slower and uses the most memory.
4. **Running headers: no parser is reliable.** Docling let your book's running header into the body text on all 3 pages, and every layout parser let some textbook headers or page numbers through (leak 0.17–0.33). Our own furniture-removal pass (repeated lines at the same position on many pages, ARCHITECTURE §5.4 step 2) is needed whatever parser wins.
5. **Headings are weak everywhere** (F1 0.33–1.0, mostly ~0.7). The section tree should come from PDF bookmarks and font statistics in our normalisation step, as planned, not from parser labels alone.
6. **Handwriting: only Marker extracts anything** (0.73). Docling and Unstructured return nothing for the photographed notes.
7. **The index page** is read as a table, row by row, by Docling and Marker. That's acceptable: the index becomes term → pages data, not lesson text. It needs its own small parser over the page's words and positions.
8. **Cross-page paragraphs:** Docling joins a paragraph that continues onto the next page and keeps one provenance entry (page, box, character span) per page. That's the behaviour the citation model wants.
9. **PyMuPDF4LLM is no longer "no ML"**: version 2.2 runs a layout heuristic and RapidOCR/Tesseract when available. It has no per-block bounding boxes, so it can't serve the citation model.

---

## Spike C: OCR engines (ADR-011)

**Reproduce:** `cd spikes/parsers && uv run python ocr_bench.py spike-output/ocr.json`. Pages rendered at 300 dpi. Accuracy = 1 − word edit distance against the full page ground truth (headers and page numbers included). Seconds per page after warm-up.

| Engine                          | Scan accuracy (3 pages) | Scan s/page | Handwriting accuracy (1 page) | Handwriting s/page |
| ------------------------------- | ----------------------: | ----------: | ----------------------------: | -----------------: |
| Internet Archive's OCR layer    |                   0.963 |           – |                             – |                  – |
| Apple Vision, accurate (ocrmac) |                   0.963 |         1.1 |                         0.310 |                1.0 |
| Apple Vision, fast              |                   0.879 |         0.4 |                         0.014 |                0.3 |
| RapidOCR                        |                   0.963 |         1.9 |                     **0.648** |                1.1 |
| Tesseract 5                     |               **0.965** |         1.2 |                         0.000 |                0.7 |
| Qwen3-VL 4B (Ollama)            |         0.000 (no text) |        ~200 |               0.000 (no text) |               ~207 |

Inside Docling (layout model + Apple Vision on the image-only scan), text accuracy was 0.991, higher than the raw engines above, because the layout step drops margin noise and orders the text.

**Qwen3-VL with `think: false` and a 2,048-token output cap returned no text at all** (~58 s per page): the model ignores the switch and spends the whole budget reasoning (`done_reason: length`, 8,160 characters of thinking, empty content). The reference platform saw the same. Re-run with thinking allowed and a 6,144-token cap (`num_ctx` 12,288): still no transcription on any of the 4 pages, at about 200 s per page. As a page OCR engine on this machine it is unusable: two orders of magnitude slower than the OCR engines, with nothing to show for it.

**Findings:** on printed scans, Tesseract, Apple Vision (accurate) and RapidOCR are equivalent (~0.96) and match the library's own OCR; Apple Vision's fast mode loses 8 points. On handwriting only RapidOCR is usable (0.65). One handwritten page is a single data point.

---

## Phase 1 stack

| Check                                                    | Result                                                                                     |
| -------------------------------------------------------- | ------------------------------------------------------------------------------------------ |
| Cross-language queue (Node → Python BullMQ), ported code | 6/6 automated scenarios pass (see [PHASE_1_FOUNDATION.md](phases/PHASE_1_FOUNDATION.md))   |
| Ollama models on disk                                    | `qwen3:4b`, `qwen3:8b`, `qwen3-vl:4b`, `qwen3-embedding:0.6b` (from the reference project) |

---

## Spike B: local models on extraction and lesson writing (ADR-008)

**Reproduce:** `cd services/ai && uv run python scripts/spike_models.py ../../evals/results/models/2026-11-29-spike-b.json` (inputs built by `spikes/parsers/build_extraction_fixture.py`). Ollama, Q4_K_M models already on disk, flash attention and q8_0 KV cache, `num_ctx` 8192, temperature 0.1 (lessons 0.3), `think: false`, JSON-schema output through the ported `LLM` client. Spike-prototype schemas; Phase 3 and 5 refine them.

**Input:** chapter 1 of OpenStax _Principles of Marketing_, parsed with Docling and split along the PDF's bookmarks into **9 analysis units** (0.7k–2.5k tokens, 466 blocks). Reference: the chapter's **52 Key Terms**, written by the textbook's authors.

### Extraction (9 units)

| Metric                                                    | Qwen3 4B |   Qwen3 8B |
| --------------------------------------------------------- | -------: | ---------: |
| Valid outputs (schema) / repairs needed                   |  9/9 / 0 |    9/9 / 0 |
| Citation validity (cited blocks exist in unit)            |     1.00 |       1.00 |
| Claims extracted (per unit)                               | 74 (8.2) | 100 (11.1) |
| Claim support (cosine ≥ 0.6 and word overlap ≥ 0.3)       | **0.96** |       0.81 |
| … with heading citations redirected to the next paragraph |     0.96 |       0.89 |
| Distinct concepts                                         |       47 |         88 |
| **Key-term recall** (52 author-written terms)             |     0.64 |   **0.83** |
| Seconds per unit                                          |   **32** |         79 |
| Output tokens per second                                  |       30 |         18 |
| Ollama memory (model + 8k KV cache)                       |   3.2 GB |     5.1 GB |

- 8B finds 19 points more of the key terms. 4B missed whole families (the five utilities, the interested-parties terms, wholesalers and retailers); 8B's misses are mostly generic words (buyer, seller, suppliers).
- 8B's lower support rate is mostly **citation granularity, not invention**: 13 of its 100 claims cite only a heading ("Place utility") instead of the paragraph under it. Redirecting a heading-only citation to the following paragraph is a deterministic rule for Phase 3.
- 8B hit the 15-concept cap in 5 of 9 units, so its recall is probably understated; the cap goes up in Phase 3.

**Time for four books (400k tokens ≈ 200 units), extrapolated:** about **1.8 h with 4B, 4.4 h with 8B**. That's slower than the CURRICULUM_DESIGN §8 estimate for 4B (60–100 min).

### Lesson writing (3 lessons, ~8 retrieved passages each, goal: "early-stage SaaS")

| Metric                             | Qwen3 4B | Qwen3 8B |
| ---------------------------------- | -------: | -------: |
| Valid outputs                      |      3/3 |      3/3 |
| Citation validity                  |     1.00 |     1.00 |
| "Stated" parts that cite evidence  |     0.57 |     0.75 |
| Support of cited "stated" parts    |     1.00 |     1.00 |
| Seconds per lesson / output tokens | 12 / 402 | 24 / 488 |

The lessons are short (~400–500 tokens) and plausible but thin: check questions are reflective ("How does your product solve a problem…?") rather than retrieval questions, and 8B labelled a SaaS-specific application as "stated" although the book never says it. Two changes for Phase 5: the validator must reject "stated" parts with no evidence (repair, then downgrade), and the lesson schema must ask for retrieval questions answered by a passage. Real lessons will be about three times longer, so ~1–1.5 min each on 8B, within the CURRICULUM_DESIGN estimate.

---

## Memory check (ADR-008)

**Reproduce:** `cd spikes/parsers && uv run python memory_check.py OUT.json`. Docker stack running; desktop apps open. Free memory from `memory_pressure`, swap from `vm.swapusage`, sampled every second.

| Situation                         | Min. system free |   Swap used | Notes                                         |
| --------------------------------- | ---------------: | ----------: | --------------------------------------------- |
| Baseline (Docker stack, no model) |              64% |     10.0 GB | Swap was already high from normal desktop use |
| Qwen3 8B loaded, `num_ctx` 8192   |              12% |     10.2 GB | Ollama reports 5.6 GB; loads in 3.6 s         |
| Docling parsing 20 pages          |              40% |     10.2 GB | Parser peak RSS 1.7 GB                        |
| **Both at once**                  |           **5%** | **11.9 GB** | Docling 2.3× slower (8.6 s vs 3.8 s)          |

Running a layout model and the 8B model together pushes the machine into swap and slows both. The `ml` queue's concurrency of 1 (one model in memory at a time, ARCHITECTURE §6.2) is necessary, not just tidy. The Docker containers use about 0.3 GB, but Docker Desktop's VM is allowed 8 GB; lowering that limit to 4 GB in Docker Desktop's settings would give the models more headroom.

---

## Phase 2: ingesting whole books

**Reproduce:** `make upload FILE=book.pdf SPACE=<id>` with `make up` and `make ai` running; placement check with `cd services/ai && uv run python scripts/check_citations.py <sourceId>`. Full numbers and method: [phases/PHASE_2_INGESTION.md](phases/PHASE_2_INGESTION.md).

| Book                               | Pages |                                  Parse | Embed | Blocks | Box check (50 sampled)                                                       |
| ---------------------------------- | ----: | -------------------------------------: | ----: | -----: | ---------------------------------------------------------------------------- |
| Your book                          |   138 |                                  ~60 s |  24 s |  1,416 | 48/50 (both misses: correct boxes)                                           |
| _Principles of Marketing_          |   707 | ~0.28 s/page (resumed after `kill -9`) | 134 s | 11,120 | 50/50                                                                        |
| _Entrepreneurship_                 |   631 |                    226 s (0.36 s/page) | 144 s |  7,296 | 50/50                                                                        |
| _Principles of Advertising_ (scan) |   398 |                    350 s (0.88 s/page) |  47 s |  2,978 | 43/49 (misses: correct boxes; comparison text missing or garbled image text) |

A 400–700-page book takes 6–7 minutes from upload to ready on the M1 Pro.

## Phase 3: extracting whole books

**Reproduce:** process a source (`make up`, `make ai`, Ollama running), then `cd services/ai && uv run python scripts/eval_extraction.py <sourceId> ../../evals/results/extraction/DATE-name.json [--private]`. Full numbers and method: [phases/PHASE_3_EXTRACTION.md](phases/PHASE_3_EXTRACTION.md).

| Book                               | Units |  Extract (Qwen3 8B) | Merge | Claims | Concepts (graph) | Recall vs Key Terms | Claim support | Duplicates |
| ---------------------------------- | ----: | ------------------: | ----: | -----: | ---------------: | ------------------: | ------------: | ---------: |
| _Principles of Marketing_ (707 pp) |   263 |  ~5.5 h (78 s/unit) |  98 s |  2,774 |      1,267 (250) |                0.85 |         0.975 |       0.05 |
| Your book (138 pp)                 |    40 | ~56 min (88 s/unit) |  12 s |    397 |         168 (81) |                 n/a |         0.925 |        0.0 |

Definition accuracy on the textbook: 0.40 strict, 0.875 same-or-partly. 0 schema failures; 1 repaired unit in 292.
