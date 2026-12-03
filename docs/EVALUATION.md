# Evaluation

Status: **Proposed** (Phase 0). Last updated: 2026-11-29.

How we know whether a curriculum is **good** and **grounded**. "The lessons read well" is not evidence; small models write fluent text that's wrong. This document defines what we measure at each stage, against what reference, and which results gate a phase.

---

## 1. Principles

1. **Three kinds of evidence, never confused:**
   - **Hard gates** are deterministic checks that must pass 100% (every citation resolves; the prerequisite graph is acyclic; no lesson comes before its prerequisites). They run on every build, in production too.
   - **Component metrics** measure each stage against a reference (human labels or human-authored data). They're how we improve the pipeline.
   - **Comparative judgments** compare the system against a baseline, blind. They answer "is the complex pipeline worth it?".
2. **Measure before building.** As in the reference (where the golden QA set was written before hybrid retrieval existed), the golden data and the baseline come before the system they judge.
3. **Human-authored references wherever possible.** The reference's biggest caveat was labels written by an LLM. Here, much of the reference data already exists, written by people (§3), and the rest is labelled by you with tooling that makes it fast.
4. **Judges are a last resort and their bias is documented.** A local judge from the same model family flatters the generator. Relative comparisons are more trustworthy than absolute scores.
5. **Results are committed** to `evals/results/` with model names, prompt versions and parser versions. Numbers in docs come only from there.

---

## 2. Parsing

The parser bake-off (Phase 1, Spike A) and parser regression tests.

**Page set:** ~60 pages, stratified: plain prose, two columns, footnotes, tables, figures with captions, sidebars and callouts, front matter, index pages, and scanned pages (clean and degraded). Half from openly licensed books (ground truth committed), half from your books (ground truth and outputs kept local, aggregates committed).

**Ground truth per page:** corrected text in reading order, block boundaries with kinds, headers/footers marked, footnotes linked, tables as cell grids. Made by correcting the best parser's output by hand (much faster than writing from scratch), with a small labelling script.

| Metric                 | Definition                                                                                |
| ---------------------- | ----------------------------------------------------------------------------------------- |
| Text accuracy          | 1 − normalised edit distance on body text                                                 |
| Reading-order accuracy | Kendall's tau between predicted and true order of body blocks                             |
| Furniture leakage      | Share of header/footer/page-number lines that end up in body blocks                       |
| Footnote separation    | Precision/recall of footnote blocks, and correct linking                                  |
| Table structure        | Cell-level F1 (or TEDS where available)                                                   |
| Heading detection      | F1 of section headings, with correct level                                                |
| Provenance             | Share of blocks with page index and a bbox that contains the text (checked automatically) |
| Speed / memory         | Seconds per page by page type; peak RSS                                                   |

**Decision rule:** the parser with the best weighted score wins, weighted toward what the rest of the pipeline needs most (reading order, furniture leakage and provenance count double). If no single parser wins every page type, the `DocumentParser` interface allows routing by page type (for example, PyMuPDF for clean prose pages and a layout model for complex ones), but only if the gain is measured.

---

## 3. Golden set for the knowledge and teaching layers

### 3.1 Sources

Openly licensed textbooks with overlapping subject matter, so alignment and disagreement can be tested and every fixture can be committed:

| Space     | Candidate sources (to confirm licences when downloading)                                                                                                                                                                       |
| --------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Marketing | OpenStax _Principles of Marketing_ (CC BY 4.0); a second openly licensed marketing textbook from the Open Textbook Library or LibreTexts (CC BY or CC BY-NC-SA); OpenStax _Entrepreneurship_ (CC BY 4.0) chapters on marketing |
| Business  | OpenStax _Introduction to Business_ and _Principles of Management_ (CC BY 4.0)                                                                                                                                                 |
| Scanned   | A public-domain book scanned by a library (Internet Archive or HathiTrust public-domain items), for OCR                                                                                                                        |

These are downloaded only from the publishers' own sites, under their stated licences, and attributed in `evals/golden/SOURCES.md`.

**Why these help so much:** OpenStax chapters come with human-written **Learning Objectives** and **Key Terms** (with definitions), and many books have a human-written back-of-book index. These are free, human-authored references for "what concepts does this chapter teach" and "what are the main points".

### 3.2 Labels you would write (about 3–4 hours in total, with tooling)

| Label set               | Size                                                                                                      | Used for                      |
| ----------------------- | --------------------------------------------------------------------------------------------------------- | ----------------------------- |
| Concept alignment pairs | ~150 pairs across two marketing books (same / broader / narrower / related / different)                   | Alignment precision/recall    |
| Prerequisite pairs      | ~100 pairs ("must understand A before B": yes / no / unsure)                                              | Prerequisite edge agreement   |
| Known disagreements     | ~10–15 cases where the books really differ, plus ~10 where they look different but agree                  | Disagreement precision/recall |
| Learner profiles        | 3 profiles (e.g. "SaaS founder, practical", "student, exam prep, theory", "manager evaluating an agency") | Goal fit                      |
| Held-out test questions | ~40 questions written from the books, never shown to the generator                                        | Learning outcome (§6)         |

A small CLI or web page shows candidate pairs (sampled to include easy, hard and borderline ones) and records answers. Candidate pairs are sampled **before** the alignment stage is tuned.

---

## 4. Component metrics

| Stage         | Metric                                                                                                                    | Reference                              | Method                     |
| ------------- | ------------------------------------------------------------------------------------------------------------------------- | -------------------------------------- | -------------------------- |
| Extract       | **Concept recall**: share of chapter Key Terms found as concepts (exact, alias, or embedding match ≥ threshold, reviewed) | OpenStax Key Terms (human)             | Deterministic + spot check |
| Extract       | Definition accuracy: extracted definition agrees with the Key Term definition                                             | OpenStax Key Terms                     | Judge, with spot check     |
| Extract       | Claim citation validity / support rate                                                                                    | —                                      | Deterministic / judge      |
| In-book merge | Duplicate rate: book concepts that are the same concept (sampled)                                                         | Sampled human check                    | Manual sample of 50        |
| Align         | Pairwise precision, recall, F1; B-cubed F1 on clusters                                                                    | Your alignment pairs                   | Deterministic              |
| Relate        | Prerequisite precision/recall against your pairs; share of cycles broken                                                  | Your prerequisite pairs                | Deterministic              |
| Synthesis     | Disagreement precision (are flagged disagreements real?) and recall on known cases                                        | Your disagreement cases                | Deterministic + manual     |
| Synthesis     | Consensus validity: consensus points cite ≥ 2 books and the claims really agree                                           | —                                      | Deterministic + judge      |
| Plan          | Coverage of the profile's must-have concepts; size vs budget; goal fit (§5)                                               | Profiles                               | Deterministic + judge      |
| Lessons       | Citation validity (gate); support rate per stated sentence; downgrade/drop rates; verbatim quotes                         | —                                      | Deterministic + judge      |
| Lessons       | Readability (grade level), length vs budget, every required part present                                                  | —                                      | Deterministic              |
| Practice      | Answerable from the cited passage; no answer leakage; distractors false per sources; duplicates                           | —                                      | Judge + deterministic      |
| Ask           | Retrieval Recall@k / MRR; answer correctness; faithfulness; refusal accuracy on unanswerable questions                    | Golden QA set (written before Phase 8) | As in the reference        |
| Systems       | Seconds per page, calls and tokens per book, peak memory, model swaps, time to first lesson                               | —                                      | `llm_calls`, stage metrics |

The extract and in-book merge rows are implemented in `scripts/eval_extraction.py` (Phase 3). Reference Key Terms are read from the bold runs of each chapter's Key Terms section in the PDF; duplicate rate uses the judge on each sampled concept and its nearest neighbour instead of a manual sample. First results: [phases/PHASE_3_EXTRACTION.md §4](phases/PHASE_3_EXTRACTION.md).

---

## 5. Comparative judgments

### 5.1 Against the baseline

The baseline (built first, in Phase 5) is approach **C** from CURRICULUM_DESIGN §2: merge the books' tables of contents into a syllabus with one LLM call, then write each lesson from hybrid-retrieved passages with the same lesson schema, citation rules and verification. Same models, same budgets. It's a strong, honest baseline: grounded, but with no concept graph.

Comparison on the golden spaces and each profile:

- **Blind pairwise preference** by you on a sample of 10 lessons and 2 full plans per profile ("which would you rather learn from, and why?"), order randomised.
- **Judge pairwise preference** on all lessons, with both orders to cancel position bias.
- **Structural metrics** for both: prerequisite violations against your labels, concept duplication across lessons, coverage of Key Terms, share of lessons with a cited cross-source perspective.

**Gate (Phase 5):** the concept-graph pipeline must beat the baseline on your blind preference and on at least two of the structural metrics, without being worse on citation support. If it doesn't, we stop and find out why before building more on top of it.

### 5.2 Goal fit

The same sources with two different profiles must give different, appropriate curricula. Measured by:

- Overlap of selected concepts between profiles (should be partial, not total).
- Judge rating of each lesson's relevance to its profile vs to the other profile (discrimination, not absolute score).
- Your blind check: given two plans, can you tell which was made for which profile?

---

## 6. Learning outcome (the metric that matters, with n = 1)

Everything above measures the artifacts. The product's purpose is learning. With one learner this can't be a study, but it can be an honest experiment:

1. Before starting a golden or real space, take the held-out test (~40 questions, written from the books by you or from end-of-chapter review questions in the open textbooks, never shown to the generator).
2. Use the app as intended for two to three weeks.
3. Take the test again at the end, and once more a week later (retention).
4. Where possible, compare with a module studied by reading the chapter only.

Results are reported as what they are: one person, one subject, no control for motivation.

---

## 7. Judges

- **Default judge: local Qwen3 8B**, as in the reference, with its bias documented (same family as the generator).
- **Optional hosted judge for the golden set only** (open-licensed books, so nothing private leaves the machine). A stronger model from another family makes absolute numbers more credible. This needs your decision (TECHNICAL_DECISIONS, open decision 5).
- Judge prompts are versioned; each judged item stores the judge model and prompt version; a 10% sample of judge verdicts is checked by hand and the agreement rate is reported.

---

## 8. Where it runs

| Suite                                                                            | When                              | Models                                                    |
| -------------------------------------------------------------------------------- | --------------------------------- | --------------------------------------------------------- |
| Unit and property tests (graph algorithms, planning, citation mapping, chunking) | Every PR (CI)                     | None                                                      |
| Snapshot tests of each LLM stage with recorded responses (replay backend)        | Every PR (CI)                     | Replay, recorded from golden (open-licensed) sources only |
| Hard gates                                                                       | Every build, every environment    | —                                                         |
| Component metrics on the golden set                                              | On demand, before closing a phase | Local (or hosted judge if approved)                       |
| Comparative judgments                                                            | Phase 5, then on major changes    | Local + you                                               |
| Learning outcome                                                                 | After Phase 7                     | You                                                       |
