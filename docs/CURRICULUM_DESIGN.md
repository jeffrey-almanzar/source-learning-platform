# Curriculum Design: from several long books to one grounded curriculum

Status: **Proposed** (Phase 0). Last updated: 2026-11-29.

This is the core design problem of the project. It explains how four books (400k+ tokens) become one curriculum organised by concept, on a 16 GB laptop, without losing a single citation on the way. [ARCHITECTURE.md](ARCHITECTURE.md) places this pipeline inside the system; [EVALUATION.md](EVALUATION.md) explains how we measure whether it works. Decisions are justified in [TECHNICAL_DECISIONS.md](TECHNICAL_DECISIONS.md) (`ADR-NNN`).

---

## 1. The problem, stated precisely

Input:

- A **space** (for example "Marketing") with 1–6 sources. Each source is a book-length PDF: 150–600 pages, 60k–200k tokens. Together, 400k+ tokens.
- A **learner profile**: goal, prior knowledge, desired depth, and optionally a time budget.

Output:

- A **concept graph**: the ideas in the sources, merged across books, with typed relations (prerequisite, part of, example of, contrasts with).
- A **learning path**: modules and lessons, prerequisites first, selected and ordered for the learner's goal.
- **Lessons** that explain each concept in plain language, combine what the sources say, and point out agreement and disagreement.
- **Practice items** (flashcards, questions, application exercises).
- **Every claim traceable** to a source passage (book, chapter, page, and the exact region on the page).

Constraints that shape everything:

| Constraint                                                | Consequence                                                                                                                                    |
| --------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------- |
| No prompt can hold 400k tokens; locally ~8k is the budget | Every LLM call sees a small, deliberately chosen slice. Global structure must be built by code from many small outputs.                        |
| Local models are small (4B–8B)                            | Small, schema-bound tasks. Code does merging, ordering, validation and bookkeeping. The model reads, names, judges and writes.                 |
| One model in memory at a time; ~25–40 tok/s output        | Hours, not minutes, for four books. The pipeline must be resumable, cached, and must not redo goal-independent work when the goal changes.     |
| Citations must survive every transformation               | Citations are IDs handed out by code, carried as data through every stage, and validated at every stage. The model never writes a page number. |

---

## 2. Approaches considered

| Approach                                                                                                                       | Why it's attractive                                   | Why it's not the main design                                                                                                                                                                                                                     |
| ------------------------------------------------------------------------------------------------------------------------------ | ----------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| **A. Full context**: put all books in one long-context prompt                                                                  | Simplest; the model "sees everything"                 | Impossible locally (KV cache for 400k tokens is tens of GB). Even hosted, recall in the middle of very long contexts is unreliable, and citations to exact pages are not verifiable.                                                             |
| **B. Summarise each book, then merge the summaries**                                                                           | Easy map-reduce                                       | Exactly what you said you don't want. Book-shaped, not concept-shaped. Summaries drop the details a lesson needs, and citations blur into "chapter 3 says".                                                                                      |
| **C. Pure RAG on demand**: merge the books' tables of contents into a syllabus, then write each lesson from retrieved passages | Cheap, fast to build, lessons are grounded            | No global view: it can't tell that "positioning" and "category design" are related, or that two books use different names for one idea; prerequisite order is guessed from TOC order; disagreements are found only by luck; coverage is unknown. |
| **D. GraphRAG-style**: entity extraction + community summaries                                                                 | Builds a global graph; proven idea                    | Designed around entities and large models, not teachable concepts and prerequisites. Its summaries don't cite exact passages. We borrow the idea (extract → graph → cluster), not the library.                                                   |
| **E. Chosen: concept graph pipeline**                                                                                          | Global structure, concept-shaped, citation-preserving | More stages to build and evaluate. Mitigated by building C first as the **baseline** that E must beat (ROADMAP Phase 5).                                                                                                                         |

**The chosen design in one sentence:** read every section of every book once with a small model to extract concepts and claims with block citations; merge concepts within each book, then across books (as an entity-resolution problem); infer relations and a prerequisite DAG; then, separately and cheaply, plan a goal-specific path over that graph and write each lesson from a bounded evidence pack.

### The key split: goal-independent knowledge vs goal-dependent teaching

```mermaid
flowchart LR
  subgraph K["Knowledge layer (goal-independent, expensive, cached per source / per source set)"]
    P[Parse → blocks] --> X[Extract concepts + claims per section] --> BM[Merge within book] --> AL[Align across books] --> RL[Relations + prerequisite DAG] --> SY[Cross-source synthesis per concept]
  end
  subgraph T["Teaching layer (goal-dependent, cheap to redo)"]
    PL[Select + order + group for the goal] --> LW[Write lessons from evidence packs] --> PR[Practice items]
  end
  RL --> PL
  SY --> LW
```

- The **knowledge layer** depends only on the sources. It runs once per book (and once per set of books for alignment). It is the expensive part: hours locally.
- The **teaching layer** depends on the learner profile. Changing your goal ("now I'm hiring a marketer, I need to evaluate their work") re-plans in minutes and rewrites only the lessons that change.
- A book added to two spaces is parsed and extracted **once** (sources are deduplicated per user by checksum; ADR-023).

Trade-off: goal-agnostic extraction can miss a nuance that only matters for your goal. Lesson writing compensates by retrieving passages again at writing time (§6.2), so the lesson sees the original text, not only the extracted claims.

---

## 3. Units and identifiers

Every stage works on units with stable, code-assigned IDs. This is what keeps citations intact (ADR-012).

| Unit                | Created by      | ID shown to models      | What it is                                                                                                                             |
| ------------------- | --------------- | ----------------------- | -------------------------------------------------------------------------------------------------------------------------------------- |
| **Block**           | parse           | `B{ordinal}`            | The atomic citable unit: a paragraph, list item, table, figure caption, footnote, quote or equation. Has page(s) and bounding box(es). |
| **Section**         | parse           | —                       | A node of the book's outline (part → chapter → section → subsection), from PDF bookmarks or detected headings.                         |
| **Analysis unit**   | segment         | —                       | 1.5k–3k tokens of consecutive blocks inside one section (sections are split or merged to fit). The input to one extraction call.       |
| **Retrieval chunk** | segment         | —                       | ~300–400 tokens of whole blocks inside one section. Embedded for hybrid search.                                                        |
| **Claim**           | extract         | `C{n}` in later prompts | An atomic statement the book makes, with ≥ 1 cited block.                                                                              |
| **Book concept**    | book merge      | `K{n}`                  | A concept as one book presents it: name, aliases, definition claim(s), supporting claims.                                              |
| **Concept**         | align           | `K{n}`                  | A canonical concept in a space: one or more book concepts from different books.                                                        |
| **Evidence item**   | lesson assembly | `E{n}`                  | A numbered claim or passage in a lesson's evidence pack.                                                                               |

Rule: **models only ever cite IDs from the context they were given.** Code validates every cited ID against that context and maps it back to blocks. A citation that doesn't validate is removed, and the claim it supported is downgraded or dropped (§7).

---

## 4. Knowledge layer, stage by stage

### 4.1 Parse (per source; deterministic + layout models)

Covered in detail in [ARCHITECTURE.md §5](ARCHITECTURE.md#5-ingestion-and-parsing). Output that matters here:

- Ordered **blocks** with kind, text, page index, printed page label and bounding boxes.
- The **section tree**, with page ranges.
- Running headers, footers and page numbers removed; footnotes kept as their own blocks and linked to the paragraph that references them; hyphenation at line ends repaired.
- Front and back matter tagged (copyright page, acknowledgements, index, bibliography) and **excluded from extraction**, but the back-of-book index is kept: it's a free signal for concept salience (§4.3) and an evaluation reference (EVALUATION §3).

### 4.2 Segment (per source; deterministic)

- **Analysis units** follow the book's structure: a section under ~3k tokens is one unit; a longer section is split at block boundaries, preferring subsection headings; tiny adjacent sections under the same parent are merged. Each unit carries its **section path** ("Ch 4 Positioning › 4.2 Choosing a frame of reference") because books rely on it for meaning.
- **Retrieval chunks**: ~350 tokens of whole blocks, one-block overlap, never crossing a chapter boundary.

Books have a structure that video transcripts don't. Using it (instead of TextTiling over embeddings, as the video platform had to) is cheaper and gives better boundaries. TextTiling stays as a fallback for sources with no detectable outline.

### 4.3 Extract (per analysis unit; Qwen3 8B, the "map" step)

One call per analysis unit, JSON-schema constrained. The prompt shows the unit's blocks as `[B0412] text…`, its section path, and a **running glossary** of concept names already extracted from this book (names only, capped at ~150 tokens) so the model reuses names instead of inventing synonyms.

Output schema `SectionExtraction` (simplified):

```text
concepts[]:   name, aliases[], kind (concept | framework | technique | principle | metric | term),
              definition: { text, block_ids[] } | null,
              is_introduced_here: bool,               # defined/explained here vs only used
              depends_on_names[]                      # names the text treats as already known
claims[]:     text, block_ids[], concept_names[],
              type (definition | principle | recommendation | evidence | example | warning | comparison),
              conditions | null,                      # "for B2B", "in early-stage companies"
              stance: stated | interpretation
examples[]:   text, block_ids[], concept_names[]
```

Validation (code, before anything is persisted):

- Every `block_ids` entry must belong to this unit. Invalid ones are removed; a claim left with no valid block is dropped (salvage, as in the reference's map step).
- A claim's text must have lexical or semantic support in its blocks (cosine ≥ threshold, content-word overlap), else it is downgraded to `interpretation` or dropped (§7).
- Up to 2 repair turns with the validation errors fed back.
- Results are cached by `hash(model, prompt_version, unit_text, glossary)` so a crash or retry never repeats a finished unit.

**Volume:** Spike B estimated ~50 units for a 100k-token book at about 80 s each on Qwen3 8B (32 s on 4B), so 1–1.2 hours per book. **Measured in Phase 3:** a 707-page textbook has 263 units and took ~5.5 hours (78 s per unit); a 138-page book has 40 units and took ~56 minutes. A large textbook is an overnight job on this laptop. 8B was chosen for its higher concept recall (ADR-008).

### 4.4 Merge within a book (per source; code + small LLM calls)

Mentions of "positioning" in chapters 2, 4 and 9 must become one **book concept**.

1. **Normalise names** (case, plurals, punctuation, acronym expansion found in the text: "customer acquisition cost (CAC)").
2. **Group** by normalised name and alias overlap (deterministic union-find).
3. **Gray zone** pairs (embedding similarity of name + definition above a threshold, but no lexical match) go to a small adjudication call: "same concept / one is a part of the other / different", with both definitions and block IDs. Batched, ~10 pairs per call.
4. **Salience** per book concept: number of supporting claims, whether it's defined, appears in a heading, appears in the back-of-book index, spread across chapters. Low-salience concepts (mentioned once, never defined) stay in the database for retrieval but don't enter the graph. This keeps a book at ~100–250 graph concepts instead of thousands of mentions.
5. **Intra-book relations** from `depends_on_names` and from order of introduction.

### 4.5 Align across books (per source set; entity resolution)

Two books say "unique value proposition" and "positioning statement". Are they one concept, two related concepts, or one inside the other? This is **entity resolution**, and we treat it with the standard pipeline: blocking → pairwise matching → clustering.

```mermaid
flowchart LR
  A[Book concepts from all sources] --> B[Blocking:<br/>kNN on embeddings of name + definition<br/>+ lexical candidates]
  B --> C{Score}
  C -->|high: same name or alias, very similar definitions| M[Auto-merge]
  C -->|low| N[No link]
  C -->|gray zone| J[LLM adjudication, batched:<br/>same / broader / narrower / related / different]
  M & J --> G[Clustering with constraints:<br/>no two concepts from one book in a cluster<br/>unless the in-book merge missed it]
  G --> K[Canonical concepts + membership]
```

- Embeddings: Qwen3-Embedding over `name + definition + top claim`, with an instruction prefix for symmetric similarity.
- Only the gray zone costs model calls. Expected: a few hundred pairs for four books, ~10 pairs per call, so tens of calls.
- `broader` / `narrower` results don't merge; they create `part_of` edges. This avoids the classic failure of collapsing "pricing" and "value-based pricing" into one concept.
- The canonical name is chosen by code (most frequent across books, shortest unambiguous), not by the model.
- **Stable identity**: each canonical concept is linked to a persistent `space_concept` (DATABASE_SCHEMA §3.6). When a source is added later, its book concepts are aligned against existing concepts first (incremental), so concept IDs, and the learner's progress attached to them, survive.

### 4.6 Relations and the prerequisite DAG (per source set)

Edges between canonical concepts: `prerequisite`, `part_of`, `example_of`, `contrasts_with`, `related`.

Prerequisite evidence comes from four independent signals, combined into one confidence score:

| Signal                    | Example                                                                                         | Cost  |
| ------------------------- | ----------------------------------------------------------------------------------------------- | ----- |
| Text cues from extraction | `depends_on_names`: a section on CAC/LTV treats "churn" as already known                        | free  |
| Definitional dependency   | B's definition mentions A by name or alias                                                      | free  |
| Order of introduction     | A is introduced before B in most books that have both                                           | free  |
| LLM judgment              | For candidate pairs only (related, close in the graph): "Must a learner understand A before B?" | small |

Then code makes it a valid DAG: cycles are broken by removing the lowest-confidence prerequisite edge in each cycle (a greedy minimum feedback arc set), and every removal is logged. Code also removes transitive redundancy for display (A → B → C makes A → C implicit).

### 4.7 Cross-source synthesis per concept (per concept; Qwen3 8B)

For each canonical concept with claims from **two or more** books, one call compares what the books say. Input: the concept's claims grouped by book, numbered `C1…Cn`, within a token budget (most salient claims per book first). Output:

```text
points[]: kind (consensus | disagreement | unique | nuance),
          text, claim_ids[] (≥ 1 per book involved),
          conditions | null      # "B says this only applies to enterprise sales"
```

Checks in code:

- A `consensus` point must cite claims from at least two books. A `disagreement` point must cite at least one claim from each side.
- Many apparent disagreements are differences of context. The schema forces `conditions` to be filled or explicitly null, and the prompt asks first "could both be true in different contexts?". Disagreements are the weakest output of small models (ROADMAP risk R5), so they're shown with their claims side by side and labelled "synthesis" (§7).

Synthesis is goal-independent, but it's computed **lazily**: only for concepts that a curriculum selects, the first time they're needed, then cached for every curriculum in the space.

---

## 5. Teaching layer: planning the path

Input: the concept graph and the learner profile. Output: modules → lessons → concepts.

```mermaid
flowchart TD
  G[Concept graph + DAG] --> R[Relevance to goal]
  P[Learner profile:<br/>goal, prior knowledge, depth, time] --> R
  R --> S[Selection:<br/>relevant concepts + prerequisite closure<br/>− known concepts → review]
  S --> M[Group into modules:<br/>community detection on the selected subgraph,<br/>respecting prerequisites]
  M --> O[Order:<br/>topological sort, ties broken by goal relevance]
  O --> L[Pack lessons:<br/>1–3 concepts, ~10–15 min each]
  L --> N[Name modules, write objectives: Qwen3 8B]
  N --> V[Validate plan in code]
```

1. **Relevance.** Each concept gets a score from (a) embedding similarity between the goal text and the concept's definition and claims, and (b) a batched LLM rating (0–3) of "how much does someone with this goal need this?", with a one-line reason shown to the learner ("Included because: early-stage pricing decisions"). Claims with `conditions` that match or contradict the goal ("for large brands") adjust the score.
2. **Selection.** Concepts above a depth-dependent threshold, plus everything they need (prerequisite closure). Concepts the learner says they know, or proves they know in the optional placement check (ARCHITECTURE §3.3), become **review items** instead of lessons. Depth sets the threshold and whether `nuance` and `disagreement` points are taught in full.
3. **Modules.** Community detection (Leiden) over the selected subgraph using `part_of` and `related` edges, then merging or splitting communities to 3–8 lessons each. Modules are ordered by the condensed prerequisite DAG.
4. **Order.** Topological order inside and across modules. Ties go to the most goal-relevant concept: practical value early, which keeps motivation up.
5. **Lessons.** Pack 1–3 tightly linked concepts per lesson within a reading budget.
6. **Naming.** One call names each module and writes 2–4 learning objectives per module (Bloom-style verbs: "explain", "apply", "compare").
7. **Validation, in code:** no concept is taught before any of its prerequisites (unless marked known); every selected concept appears in exactly one lesson; module sizes within bounds; the time budget is respected (or the plan reports what it cut, and why).

**The learner can edit the plan**: reorder lessons, mark concepts known, remove a module, or ask to go deeper on a topic. Edits are re-validated and re-planned locally; nothing is re-extracted.

Planning works on a graph of a few hundred nodes. Apart from relevance scoring and naming, it's pure code, so it runs in minutes and is fully unit-testable.

---

## 6. Teaching layer: writing lessons

### 6.1 Lesson shape

Each lesson follows one structure, chosen for how people learn (ARCHITECTURE §3) and kept in a shared JSON Schema (`lesson-document.schema.json`, ADR-019):

| Part                     | Content                                                                                                                | Grounding                     |
| ------------------------ | ---------------------------------------------------------------------------------------------------------------------- | ----------------------------- |
| Why this matters for you | One short paragraph linking the concept to your goal                                                                   | interpretation (labelled)     |
| The idea                 | Plain-language explanation, key terms defined                                                                          | stated, cited                 |
| What the sources say     | Consensus, disagreements (with conditions), unique contributions, side by side per book                                | synthesis, cited to each book |
| Example                  | A worked example from the sources when one exists; otherwise an AI example applied to your situation, clearly labelled | stated or interpretation      |
| Common mistakes          | From `warning` claims                                                                                                  | stated, cited                 |
| Check yourself           | 2–4 retrieval questions answered right in the lesson                                                                   | each answer cites its passage |
| Apply it                 | A short exercise in your context ("Write a positioning statement for your SaaS")                                       | interpretation                |
| Read more                | The 2–4 best passages to read in the original books, with page ranges                                                  | links                         |

### 6.2 Evidence packs

Lessons are never written "from memory". For each lesson, code builds an **evidence pack** under a token budget (~4–5k tokens):

1. Synthesis points for the lesson's concepts (with their claims).
2. The most salient claims per concept per book.
3. **Fresh passages**: hybrid retrieval (dense + full-text, RRF) over the space's retrieval chunks with the concept names and the goal as the query. This recovers context that goal-agnostic extraction didn't keep.
4. Short descriptions of linked concepts already taught (for continuity: "As you saw in _Customer segments_…").

Each item is numbered `E1…En` and the model cites `[E3]`. Code maps `E` numbers to claims and passages, and those to blocks.

### 6.3 The lesson graph (LangGraph)

```text
assemble_evidence → draft (Qwen3 8B, JSON schema) → validate citations → verify grounding
   → repair (≤ 2, with errors fed back) → downgrade/drop unsupported statements → persist
```

Lesson writing is the slowest teaching step (~1–2 minutes per lesson locally, to be measured). So it's **just-in-time** (ADR-017): the first module is written when the curriculum is published; the rest are written in the background in path order, and opening a lesson that isn't ready moves it to the front of the queue (BullMQ priority).

### 6.4 Practice items

Generated per concept from the same evidence pack, after the lesson:

- **Flashcards**: question → answer, or cloze deletions on definitions. Each card cites its block. Cards are deduplicated against existing cards for the same concept.
- **Multiple-choice questions** with distractors taken from _sibling concepts_ in the graph (plausible, but wrong), never invented facts.
- **Short-answer questions** with a reference answer and a rubric drawn from the cited claims.
- **Application exercises** for the goal (no single right answer; feedback is labelled interpretation).

Checks: the answer must be supported by the cited passage (grounding check); the question must not contain its own answer; distractors must not be true according to the sources.

---

## 7. The citation model

### 7.1 From pixels to lesson sentences

```mermaid
flowchart LR
  pg[PDF page + bbox] --> blk[Block B0412<br/>page 87, label '71', bbox]
  blk --> clm[Claim<br/>claim_evidence → blocks]
  clm --> bc[Book concept<br/>definition + claims]
  bc --> cc[Canonical concept]
  clm --> syn[Synthesis point<br/>→ claims per book]
  blk --> chk[Retrieval chunk<br/>block range]
  syn & clm & chk --> ev[Evidence pack E1..En]
  ev --> les[Lesson sentence ‹E3›<br/>→ lesson_citations → blocks]
```

Every derived artifact stores its evidence as **references to blocks** (directly, or through claims that reference blocks), never as text the model wrote about where something came from. Blocks store:

- `page_index` (0-based position in the PDF, for the viewer) and `page_label` (the printed page number readers expect: "p. 71", or "xiv" in front matter). The two differ in almost every book.
- `bboxes`: one or more rectangles (a paragraph can continue onto the next page), in PDF points, for highlighting the passage in the viewer.
- The section path, so a citation reads "_Obviously Awesome_, ch. 4 _Positioning_, p. 71".

Clicking a citation opens the built-in PDF viewer (pdf.js) at that page with the passage highlighted.

### 7.2 Grounding labels

Three labels, not two, because combining sources is itself an inference:

| Label                                 | Meaning                                                                                  | Rule                                                                        |
| ------------------------------------- | ---------------------------------------------------------------------------------------- | --------------------------------------------------------------------------- |
| **From your sources** (`stated`)      | Says what a source says                                                                  | Must cite ≥ 1 block; must pass the support check                            |
| **Synthesis**                         | Compares or combines sources ("both books agree…", "A recommends X, B warns against it") | Must cite blocks from every source it names                                 |
| **AI explanation** (`interpretation`) | Analogy, application to your goal, generated example, or anything not in the sources     | No citation required; visually distinct; never presented as a source's view |

The Ask chat uses the same vocabulary plus "Not covered in your sources" (ARCHITECTURE §7.4).

### 7.3 Verification at every stage

| Check                                                       | Where                                 | Kind                                    | On failure                                  |
| ----------------------------------------------------------- | ------------------------------------- | --------------------------------------- | ------------------------------------------- |
| Cited ID exists in the given context                        | Every LLM step                        | deterministic                           | Remove citation; repair turn                |
| `stated` item has ≥ 1 valid citation                        | Every LLM step                        | deterministic                           | Downgrade to `interpretation`               |
| Support: cosine(claim, cited text) and content-word overlap | Extract, synthesis, lessons, practice | deterministic + embeddings              | Downgrade weak items, drop unrelated ones   |
| Synthesis cites every source it names                       | Synthesis, lessons                    | deterministic (book names → source IDs) | Downgrade to `interpretation`               |
| Quotes are verbatim                                         | Lessons, practice                     | deterministic (normalised text match)   | Replace with the cited block's text or drop |
| All persisted citations resolve to a page and bbox          | Publish                               | deterministic, SQL                      | **Publish fails** (hard gate)               |

Drop and downgrade rates are recorded per stage as quality metrics (`quality` JSON on each artifact and in EVALUATION results).

---

## 8. Cost and time budget (estimates; to be replaced by measurements)

For four books, 400k tokens total, on the M1 Pro 16 GB, one model resident at a time:

| Stage                         | Model                  | Rough count                | Rough time locally                                                  |
| ----------------------------- | ---------------------- | -------------------------- | ------------------------------------------------------------------- |
| Parse (born-digital)          | Docling                | ~1,400 pages               | ~5 min (measured 0.21 s/page)                                       |
| Parse (if scanned, OCR)       | Docling + Apple Vision | per scanned page           | ~0.8 s per page (measured)                                          |
| Embed chunks                  | Qwen3-Embedding        | ~1,200 chunks              | a few minutes                                                       |
| Extract                       | Qwen3 8B               | ~200 calls                 | ~4.4 h (measured 79 s/section; 4B: ~1.8 h)                          |
| Merge within books            | Qwen3 4B               | tens of calls              | 5–15 min                                                            |
| Align across books            | Qwen3 4B               | tens of calls              | 10–20 min                                                           |
| Relations                     | Qwen3 4B               | tens of calls              | 10–20 min                                                           |
| **Knowledge layer total**     |                        |                            | **~5–6 hours** with 8B extraction, ~2.5–3 h with 4B (run overnight) |
| Plan                          | Qwen3 8B               | a few calls                | 2–5 min                                                             |
| Synthesis (selected concepts) | Qwen3 8B               | ~40–100 calls, lazy        | 1–2 min each                                                        |
| First module of lessons       | Qwen3 8B               | ~5–8 lessons               | 10–20 min                                                           |
| Remaining lessons             | Qwen3 8B               | ~30–60 lessons, background | 1–2 h, in background                                                |

With a hosted model the same pipeline runs in minutes (parallel calls; ADR-007 keeps that path open), but nothing goes to a hosted provider unless you turn it on for a space.

---

## 9. What will not work well (honest expectations)

- **Disagreement detection** with 4B–8B models will produce false disagreements (different contexts read as contradictions) and miss subtle ones. Mitigation: conditions field, side-by-side claims, "synthesis" label, and measured precision. A hosted model for synthesis only is the most valuable upgrade if you allow it.
- **Abstract concepts with different vocabularies** across books ("jobs to be done" vs "customer motivation") will sometimes not merge. They will still appear as `related` if their embeddings are close, so the learner sees the link.
- **Prerequisite edges** are judgment calls even for experts. We measure agreement with your labels, not "truth".
- **Highly visual books** (diagrams carry the argument) lose information: figures get a caption and a short vision-model description, not full understanding.
- **Time to first lesson** is hours for a new space locally. The UI shows progress per book and stage, and the first module is prioritised.
