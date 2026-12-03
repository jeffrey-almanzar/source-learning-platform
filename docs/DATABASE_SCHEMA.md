# Database Schema (Initial Proposal)

Status: **Proposed** (Phase 0). PostgreSQL 16 with `pgvector`, `citext` and `pgcrypto`.

The schema will be implemented as Drizzle definitions with generated SQL migrations (ADR-027). The DDL below is the reviewable intent; exact types may change during implementation, and tables arrive in the phase that needs them (§6).

---

## 1. Conventions

- **Primary keys:** app-generated **UUIDv7** for entities. High-volume rows (`source_blocks`, `source_chunks`, `claims`, `reviews`) use `bigint` identity keys.
- **Timestamps:** `timestamptz`; `created_at` everywhere, `updated_at` where rows change.
- **Ownership:** every user-facing query reaches `owner_id` (through `spaces` or `sources`). One guard/policy in NestJS applies it.
- **Write ownership:** **N** = written by NestJS, **P** = written by Python (ADR-003), enforced with two Postgres roles (`lp_api`, `lp_ai`), each granted write access only to its tables.
- **Versioned artifacts:** AI artifacts belong to a `processing_job`. `sources.active_job_id` and `spaces.active_curriculum_id` point to what is shown. Reprocessing never destroys the current version; old versions are purged by a cleanup job.
- **Citations are rows with foreign keys to `source_blocks`**, never free text and never arrays of IDs (arrays can't carry foreign keys). The database refuses a citation to a block that doesn't exist (ADR-012).
- **Learner state references stable concepts** (`space_concepts`), never a curriculum version (ADR-022).

---

## 2. Entity-relationship overview

```mermaid
erDiagram
  users ||--o{ spaces : owns
  users ||--o{ sources : owns
  spaces ||--o{ learner_profiles : "versions of"
  spaces ||--o{ space_sources : includes
  sources ||--o{ space_sources : "used in"
  sources ||--o{ processing_jobs : "processed by"
  spaces ||--o{ processing_jobs : "built by"
  processing_jobs ||--o{ processing_stages : has

  processing_jobs ||--o{ source_pages : "parse output"
  processing_jobs ||--o{ source_sections : "parse output"
  source_sections ||--o{ source_blocks : contains
  source_blocks ||--o{ source_chunks : "grouped into"

  source_blocks ||--o{ claim_evidence : "cited by"
  claims ||--o{ claim_evidence : has
  book_concepts ||--o{ book_concept_claims : has
  claims ||--o{ book_concept_claims : "supports"

  knowledge_graphs ||--o{ concepts : has
  concepts ||--o{ concept_members : "merges"
  book_concepts ||--o{ concept_members : "member of"
  space_concepts ||--o{ concepts : "stable identity of"
  concepts ||--o{ concept_edges : "from/to"
  concepts ||--o| concept_syntheses : has
  concept_syntheses ||--o{ synthesis_citations : cites

  knowledge_graphs ||--o{ curricula : "planned on"
  learner_profiles ||--o{ curricula : "planned for"
  curricula ||--o{ modules : has
  modules ||--o{ lessons : has
  lessons ||--o{ lesson_concepts : teaches
  lessons ||--o{ lesson_citations : cites
  lessons ||--o{ practice_items : has
  practice_items ||--o{ practice_item_citations : cites

  space_concepts ||--o{ cards : about
  cards ||--|| card_states : "FSRS state"
  cards ||--o{ reviews : logs
  space_concepts ||--o{ concept_mastery : "mastery of"
  spaces ||--o{ conversations : has
  conversations ||--o{ messages : contains
```

---

## 3. DDL

### 3.1 Extensions and enums

```sql
CREATE EXTENSION IF NOT EXISTS citext;
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TYPE source_format   AS ENUM ('pdf', 'epub', 'markdown', 'text');
CREATE TYPE source_status   AS ENUM ('uploading', 'uploaded', 'processing', 'ready', 'failed');
CREATE TYPE space_status    AS ENUM ('draft', 'building', 'ready', 'stale');
CREATE TYPE depth_level     AS ENUM ('overview', 'working', 'deep');
CREATE TYPE job_type        AS ENUM ('source', 'curriculum', 'lesson');
CREATE TYPE job_status      AS ENUM ('queued', 'running', 'succeeded', 'failed', 'cancelled');
CREATE TYPE stage_status    AS ENUM ('pending', 'running', 'succeeded', 'failed', 'skipped');
CREATE TYPE block_kind      AS ENUM ('paragraph', 'heading', 'list_item', 'table', 'figure', 'caption',
                                     'footnote', 'quote', 'code', 'equation', 'sidebar');
CREATE TYPE section_role    AS ENUM ('front_matter', 'body', 'back_matter', 'index', 'bibliography');
CREATE TYPE concept_kind    AS ENUM ('concept', 'framework', 'technique', 'principle', 'metric', 'term');
CREATE TYPE claim_type      AS ENUM ('definition', 'principle', 'recommendation', 'evidence',
                                     'example', 'warning', 'comparison');
CREATE TYPE grounding       AS ENUM ('stated', 'synthesis', 'interpretation');
CREATE TYPE edge_kind       AS ENUM ('prerequisite', 'part_of', 'example_of', 'contrasts_with', 'related');
CREATE TYPE member_relation AS ENUM ('same', 'narrower');
CREATE TYPE practice_kind   AS ENUM ('flashcard', 'cloze', 'mcq', 'short_answer', 'exercise', 'placement');
CREATE TYPE lesson_status   AS ENUM ('planned', 'queued', 'writing', 'ready', 'failed');
CREATE TYPE progress_status AS ENUM ('not_started', 'in_progress', 'completed', 'skipped_known');
CREATE TYPE message_role    AS ENUM ('user', 'assistant');
```

### 3.2 Identity (N)

`users` and `refresh_tokens` exactly as in the reference (Argon2id hash, token families with reuse detection).

### 3.3 Spaces and profiles (N)

```sql
CREATE TABLE spaces (
  id                    uuid PRIMARY KEY,
  owner_id              uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  title                 text NOT NULL,
  status                space_status NOT NULL DEFAULT 'draft',
  active_curriculum_id  uuid,                       -- FK added after curricula
  hosted_tasks          text[] NOT NULL DEFAULT '{}', -- tasks allowed to use a hosted provider (ADR-007); empty = all local
  created_at            timestamptz NOT NULL DEFAULT now(),
  updated_at            timestamptz NOT NULL DEFAULT now(),
  deleted_at            timestamptz
);
CREATE INDEX spaces_owner_idx ON spaces (owner_id, id DESC) WHERE deleted_at IS NULL;

CREATE TABLE learner_profiles (                    -- immutable versions; a change inserts a new row
  id               uuid PRIMARY KEY,
  space_id         uuid NOT NULL REFERENCES spaces(id) ON DELETE CASCADE,
  version          integer NOT NULL,
  goal             text NOT NULL,
  prior_knowledge  text,
  depth            depth_level NOT NULL DEFAULT 'working',
  minutes_per_week integer,
  created_at       timestamptz NOT NULL DEFAULT now(),
  UNIQUE (space_id, version)
);

CREATE TABLE plan_edits (                          -- learner's edits; applied as constraints by the next plan
  id          uuid PRIMARY KEY,
  space_id    uuid NOT NULL REFERENCES spaces(id) ON DELETE CASCADE,
  kind        text NOT NULL CHECK (kind IN ('mark_known','unmark_known','remove_module','reorder','go_deeper')),
  payload     jsonb NOT NULL,                       -- references space_concepts / lessons
  created_at  timestamptz NOT NULL DEFAULT now()
);
```

### 3.4 Sources, uploads and processing (N, with P updating metadata and stage status)

```sql
CREATE TABLE sources (
  id               uuid PRIMARY KEY,
  owner_id         uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  title            text NOT NULL,
  authors          text[],
  format           source_format NOT NULL,
  status           source_status NOT NULL DEFAULT 'uploading',
  original_filename text,
  storage_key      text,
  size_bytes       bigint CHECK (size_bytes >= 0),
  checksum_sha256  bytea,
  -- populated by `probe` (P)
  page_count       integer,
  language         text,                            -- BCP-47; drives FTS config
  pdf_metadata     jsonb,
  active_job_id    uuid,                            -- FK added after processing_jobs
  created_at       timestamptz NOT NULL DEFAULT now(),
  updated_at       timestamptz NOT NULL DEFAULT now(),
  deleted_at       timestamptz
);
CREATE UNIQUE INDEX sources_owner_checksum_uq ON sources (owner_id, checksum_sha256)
  WHERE deleted_at IS NULL AND checksum_sha256 IS NOT NULL;  -- ADR-023 dedupe

CREATE TABLE space_sources (
  space_id   uuid NOT NULL REFERENCES spaces(id) ON DELETE CASCADE,
  source_id  uuid NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
  added_at   timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (space_id, source_id)
);

-- upload_sessions: as in the reference, keyed to sources instead of videos.

CREATE TABLE processing_jobs (
  id                  uuid PRIMARY KEY,
  job_type            job_type NOT NULL,
  source_id           uuid REFERENCES sources(id) ON DELETE CASCADE,
  space_id            uuid REFERENCES spaces(id) ON DELETE CASCADE,
  lesson_id           uuid,                          -- for lesson jobs; FK added after lessons
  status              job_status NOT NULL DEFAULT 'queued',
  idempotency_key     text UNIQUE,
  pipeline_version    text NOT NULL,                  -- prompt + parser + model routing fingerprint
  error_code          text,
  error_message       text,
  cancel_requested_at timestamptz,
  created_at          timestamptz NOT NULL DEFAULT now(),
  started_at          timestamptz,
  finished_at         timestamptz,
  CHECK ( (job_type = 'source'     AND source_id IS NOT NULL AND space_id IS NULL)
       OR (job_type = 'curriculum' AND space_id  IS NOT NULL AND source_id IS NULL)
       OR (job_type = 'lesson'     AND space_id  IS NOT NULL AND lesson_id IS NOT NULL) )
);
-- One active source job per source, one active curriculum job per space
CREATE UNIQUE INDEX jobs_active_source_uq ON processing_jobs (source_id)
  WHERE job_type = 'source' AND status IN ('queued','running');
CREATE UNIQUE INDEX jobs_active_curriculum_uq ON processing_jobs (space_id)
  WHERE job_type = 'curriculum' AND status IN ('queued','running');

-- processing_stages: as in the reference (job_id, stage text, status, attempt, progress,
-- heartbeat_at, metrics jsonb, error_code), with stage names validated per job type by the
-- stage registry rather than one global enum.
```

### 3.5 Parse artifacts (P)

```sql
CREATE TABLE source_pages (
  job_id          uuid NOT NULL REFERENCES processing_jobs(id) ON DELETE CASCADE,
  page_index      integer NOT NULL,                 -- 0-based position in the PDF
  page_label      text,                             -- printed label: '71', 'xiv'
  width_pt        real NOT NULL,
  height_pt       real NOT NULL,
  has_text_layer  boolean NOT NULL,
  ocr_used        boolean NOT NULL DEFAULT false,
  ocr_confidence  real,
  parse_status    text NOT NULL DEFAULT 'ok' CHECK (parse_status IN ('ok','partial','failed')),
  PRIMARY KEY (job_id, page_index)
);

CREATE TABLE source_sections (
  id          uuid PRIMARY KEY,
  job_id      uuid NOT NULL REFERENCES processing_jobs(id) ON DELETE CASCADE,
  source_id   uuid NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
  parent_id   uuid REFERENCES source_sections(id) ON DELETE CASCADE,
  ordinal     integer NOT NULL,                     -- document order
  level       smallint NOT NULL,                    -- 1 = part/chapter, 2 = section, …
  title       text NOT NULL,
  path        text[] NOT NULL,                      -- ['4 Positioning', '4.2 Frame of reference']
  role        section_role NOT NULL DEFAULT 'body',
  page_start  integer NOT NULL,
  page_end    integer NOT NULL,
  UNIQUE (job_id, ordinal)
);

CREATE TABLE source_blocks (                       -- the atomic citable unit (ADR-012)
  id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  job_id          uuid NOT NULL REFERENCES processing_jobs(id) ON DELETE CASCADE,
  source_id       uuid NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
  section_id      uuid NOT NULL REFERENCES source_sections(id) ON DELETE CASCADE,
  ordinal         integer NOT NULL,                 -- B{ordinal} in prompts
  kind            block_kind NOT NULL,
  text            text NOT NULL,
  page_start      integer NOT NULL,                 -- page_index
  page_end        integer NOT NULL,
  page_label      text,                             -- label of page_start
  bboxes          jsonb NOT NULL,                   -- [{page, x0, y0, x1, y1}] in PDF points
  locator         jsonb,                            -- future non-PDF locators (EPUB offsets, video ms)
  token_count     integer NOT NULL,
  ocr             boolean NOT NULL DEFAULT false,
  ocr_confidence  real,
  footnote_of     bigint REFERENCES source_blocks(id),
  UNIQUE (job_id, ordinal),
  CHECK (page_end >= page_start)
);
CREATE INDEX source_blocks_section_idx ON source_blocks (section_id, ordinal);

CREATE TABLE source_index_terms (                  -- back-of-book index, if present
  job_id       uuid NOT NULL REFERENCES processing_jobs(id) ON DELETE CASCADE,
  term         text NOT NULL,
  page_labels  text[] NOT NULL,
  PRIMARY KEY (job_id, term)
);

CREATE TABLE source_chunks (                       -- retrieval chunks (ADR-020)
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  job_id       uuid NOT NULL REFERENCES processing_jobs(id) ON DELETE CASCADE,
  source_id    uuid NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
  section_id   uuid NOT NULL REFERENCES source_sections(id) ON DELETE CASCADE,
  block_from   bigint NOT NULL REFERENCES source_blocks(id),
  block_to     bigint NOT NULL REFERENCES source_blocks(id),
  text         text NOT NULL,
  token_count  integer NOT NULL,
  embedding    vector(1024),
  fts_config   regconfig NOT NULL DEFAULT 'english',     -- from sources.language; your books are English
  tsv          tsvector GENERATED ALWAYS AS (to_tsvector(fts_config, text)) STORED
);
CREATE INDEX source_chunks_job_idx ON source_chunks (job_id);
CREATE INDEX source_chunks_tsv_idx ON source_chunks USING gin (tsv);
-- No HNSW index at first: per-space corpora are ~1–2k rows and exact scan is fast enough.
-- Add `USING hnsw (embedding vector_cosine_ops)` if measured latency requires it.
```

### 3.6 Knowledge layer (P)

```sql
CREATE TABLE claims (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  job_id       uuid NOT NULL REFERENCES processing_jobs(id) ON DELETE CASCADE,  -- source job
  source_id    uuid NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
  unit_ordinal integer NOT NULL,                    -- analysis unit, then position in its
  ordinal      integer NOT NULL,                    --   extraction: UNIQUE (job_id, unit_ordinal, ordinal)
  text         text NOT NULL,
  claim_type   claim_type NOT NULL,
  conditions   text,                                -- 'for B2B', 'early-stage only'
  grounding    grounding NOT NULL CHECK (grounding IN ('stated','interpretation')),
  support      real,                                -- support score from verification
  embedding    vector(1024)
);

CREATE TABLE claim_evidence (
  claim_id  bigint NOT NULL REFERENCES claims(id) ON DELETE CASCADE,
  block_id  bigint NOT NULL REFERENCES source_blocks(id) ON DELETE CASCADE,
  PRIMARY KEY (claim_id, block_id)
);

CREATE TABLE book_concepts (
  id               uuid PRIMARY KEY,
  job_id           uuid NOT NULL REFERENCES processing_jobs(id) ON DELETE CASCADE,
  source_id        uuid NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
  name             text NOT NULL,
  normalized_name  text NOT NULL,
  aliases          text[] NOT NULL DEFAULT '{}',
  kind             concept_kind NOT NULL,
  salience         real NOT NULL,
  in_graph         boolean NOT NULL,                -- above the salience threshold
  first_block_id   bigint REFERENCES source_blocks(id),  -- where it is introduced
  mention_count    integer NOT NULL,                -- analysis units that mention it
  embedding        vector(1024)                     -- name + definition (gray-zone matching, align)
);
CREATE INDEX book_concepts_job_idx ON book_concepts (job_id, normalized_name);

CREATE TABLE book_concept_claims (
  book_concept_id  uuid NOT NULL REFERENCES book_concepts(id) ON DELETE CASCADE,
  claim_id         bigint NOT NULL REFERENCES claims(id) ON DELETE CASCADE,
  role             claim_type NOT NULL,
  PRIMARY KEY (book_concept_id, claim_id)
);

-- Relations inside one book (CURRICULUM_DESIGN §4.4 step 5), inputs to Phase 4's graph.
-- prerequisite: from = the concept the text treats as known, to = the one that needs it.
-- part_of:      from = the part (or kind, or special case), to = the whole.
CREATE TABLE book_concept_edges (
  job_id   uuid NOT NULL REFERENCES processing_jobs(id) ON DELETE CASCADE,
  from_id  uuid NOT NULL REFERENCES book_concepts(id) ON DELETE CASCADE,
  to_id    uuid NOT NULL REFERENCES book_concepts(id) ON DELETE CASCADE,
  kind     edge_kind NOT NULL,
  origin   text NOT NULL,                           -- 'depends_on' | 'adjudicated'
  weight   real NOT NULL DEFAULT 1,                 -- how many mentions said so
  PRIMARY KEY (from_id, to_id, kind),
  CHECK (from_id <> to_id)
);

-- Stable concept identity per space; survives rebuilds (ADR-022)
CREATE TABLE space_concepts (
  id          uuid PRIMARY KEY,
  space_id    uuid NOT NULL REFERENCES spaces(id) ON DELETE CASCADE,
  name        text NOT NULL,                        -- latest canonical name
  created_at  timestamptz NOT NULL DEFAULT now(),
  retired_at  timestamptz                           -- no longer in the current graph
);

CREATE TABLE knowledge_graphs (                    -- one per curriculum job that ran align/relate
  id              uuid PRIMARY KEY,
  job_id          uuid NOT NULL UNIQUE REFERENCES processing_jobs(id) ON DELETE CASCADE,
  space_id        uuid NOT NULL REFERENCES spaces(id) ON DELETE CASCADE,
  source_job_ids  uuid[] NOT NULL,                  -- the exact source versions it was built from
  quality         jsonb NOT NULL DEFAULT '{}',      -- gray-zone count, cycles broken, drop rates
  created_at      timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE concepts (
  id                uuid PRIMARY KEY,
  graph_id          uuid NOT NULL REFERENCES knowledge_graphs(id) ON DELETE CASCADE,
  space_concept_id  uuid NOT NULL REFERENCES space_concepts(id),
  name              text NOT NULL,
  kind              concept_kind NOT NULL,
  definition        text,                           -- chosen definition claim's text
  definition_claim  bigint REFERENCES claims(id),
  source_count      smallint NOT NULL,
  embedding         vector(1024),
  UNIQUE (graph_id, space_concept_id)
);

CREATE TABLE concept_members (
  concept_id       uuid NOT NULL REFERENCES concepts(id) ON DELETE CASCADE,
  book_concept_id  uuid NOT NULL REFERENCES book_concepts(id) ON DELETE CASCADE,
  relation         member_relation NOT NULL DEFAULT 'same',
  decided_by       text NOT NULL CHECK (decided_by IN ('lexical','embedding','llm')),
  confidence       real NOT NULL,
  PRIMARY KEY (concept_id, book_concept_id)
);

CREATE TABLE concept_edges (
  graph_id     uuid NOT NULL REFERENCES knowledge_graphs(id) ON DELETE CASCADE,
  from_id      uuid NOT NULL REFERENCES concepts(id) ON DELETE CASCADE,
  to_id        uuid NOT NULL REFERENCES concepts(id) ON DELETE CASCADE,
  kind         edge_kind NOT NULL,
  confidence   real NOT NULL,
  signals      jsonb NOT NULL,                      -- {text_cue, definitional, order, llm}
  removed      boolean NOT NULL DEFAULT false,      -- dropped to break a cycle (kept for audit)
  PRIMARY KEY (graph_id, from_id, to_id, kind),
  CHECK (from_id <> to_id)
);

CREATE TABLE concept_syntheses (                   -- "what the sources say"; lazy, cached per graph
  concept_id      uuid PRIMARY KEY REFERENCES concepts(id) ON DELETE CASCADE,
  document        jsonb NOT NULL,                   -- validated against synthesis-document.schema.json
  prompt_version  text NOT NULL,
  model           text NOT NULL,
  quality         jsonb NOT NULL DEFAULT '{}',
  created_at      timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE synthesis_citations (
  concept_id  uuid NOT NULL REFERENCES concept_syntheses(concept_id) ON DELETE CASCADE,
  marker      smallint NOT NULL,                    -- referenced from the document as [[n]]
  claim_id    bigint NOT NULL REFERENCES claims(id),
  PRIMARY KEY (concept_id, marker)
);
```

### 3.7 Teaching layer (P)

```sql
CREATE TABLE curricula (
  id            uuid PRIMARY KEY,
  job_id        uuid NOT NULL UNIQUE REFERENCES processing_jobs(id) ON DELETE CASCADE,
  space_id      uuid NOT NULL REFERENCES spaces(id) ON DELETE CASCADE,
  graph_id      uuid NOT NULL REFERENCES knowledge_graphs(id),
  profile_id    uuid NOT NULL REFERENCES learner_profiles(id),
  strategy      text NOT NULL DEFAULT 'graph' CHECK (strategy IN ('graph','baseline_rag')),
  plan_report   jsonb NOT NULL,                     -- what was cut and why, budgets, validation results
  published_at  timestamptz,
  created_at    timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE spaces ADD CONSTRAINT spaces_active_curriculum_fk
  FOREIGN KEY (active_curriculum_id) REFERENCES curricula(id);

CREATE TABLE modules (
  id             uuid PRIMARY KEY,
  curriculum_id  uuid NOT NULL REFERENCES curricula(id) ON DELETE CASCADE,
  ordinal        smallint NOT NULL,
  title          text NOT NULL,
  objectives     text[] NOT NULL,
  UNIQUE (curriculum_id, ordinal)
);

CREATE TABLE lessons (
  id              uuid PRIMARY KEY,
  module_id       uuid NOT NULL REFERENCES modules(id) ON DELETE CASCADE,
  ordinal         smallint NOT NULL,
  title           text NOT NULL,
  why_included    text NOT NULL,                    -- relevance reason shown to the learner
  status          lesson_status NOT NULL DEFAULT 'planned',
  content         jsonb,                            -- lesson-document.schema.json (ADR-019)
  prompt_version  text,
  model           text,
  quality         jsonb NOT NULL DEFAULT '{}',      -- support rate, downgrades, drops
  written_at      timestamptz,
  UNIQUE (module_id, ordinal)
);

CREATE TABLE lesson_concepts (
  lesson_id   uuid NOT NULL REFERENCES lessons(id) ON DELETE CASCADE,
  concept_id  uuid NOT NULL REFERENCES concepts(id),
  role        text NOT NULL CHECK (role IN ('primary','review','mentioned')),
  PRIMARY KEY (lesson_id, concept_id)
);

CREATE TABLE lesson_citations (
  lesson_id    uuid NOT NULL REFERENCES lessons(id) ON DELETE CASCADE,
  marker       smallint NOT NULL,                   -- referenced from content as [[n]]
  block_from   bigint NOT NULL REFERENCES source_blocks(id),
  block_to     bigint NOT NULL REFERENCES source_blocks(id),  -- adjacent blocks only
  claim_id     bigint REFERENCES claims(id),        -- when it came through a claim
  PRIMARY KEY (lesson_id, marker)
);

CREATE TABLE practice_items (
  id            uuid PRIMARY KEY,
  lesson_id     uuid REFERENCES lessons(id) ON DELETE CASCADE,  -- null for placement items
  curriculum_id uuid NOT NULL REFERENCES curricula(id) ON DELETE CASCADE,
  concept_id    uuid NOT NULL REFERENCES concepts(id),
  kind          practice_kind NOT NULL,
  body          jsonb NOT NULL,                     -- practice-item.schema.json: prompt, answer, options, rubric
  content_hash  bytea NOT NULL,
  quality       jsonb NOT NULL DEFAULT '{}'
);

CREATE TABLE practice_item_citations (
  practice_item_id  uuid NOT NULL REFERENCES practice_items(id) ON DELETE CASCADE,
  block_id          bigint NOT NULL REFERENCES source_blocks(id),
  PRIMARY KEY (practice_item_id, block_id)
);
```

### 3.8 Learning state (N)

```sql
CREATE TABLE cards (
  id                uuid PRIMARY KEY,
  space_id          uuid NOT NULL REFERENCES spaces(id) ON DELETE CASCADE,
  space_concept_id  uuid NOT NULL REFERENCES space_concepts(id),
  practice_item_id  uuid REFERENCES practice_items(id) ON DELETE SET NULL,  -- origin, if generated
  front             text NOT NULL,                  -- copied, so cards survive curriculum rebuilds
  back              text NOT NULL,
  citations         jsonb NOT NULL DEFAULT '[]',    -- snapshot: [{source_id, page_label, block_id}]
  content_hash      bytea NOT NULL,
  edited_by_user    boolean NOT NULL DEFAULT false,
  suspended         boolean NOT NULL DEFAULT false,
  reported_reason   text,
  created_at        timestamptz NOT NULL DEFAULT now(),
  updated_at        timestamptz NOT NULL DEFAULT now(),
  UNIQUE (space_id, content_hash)
);

CREATE TABLE card_states (                         -- FSRS memory state (ADR-021)
  card_id         uuid PRIMARY KEY REFERENCES cards(id) ON DELETE CASCADE,
  due             timestamptz NOT NULL,
  stability       real NOT NULL,
  difficulty      real NOT NULL,
  state           smallint NOT NULL,                -- new / learning / review / relearning
  reps            integer NOT NULL DEFAULT 0,
  lapses          integer NOT NULL DEFAULT 0,
  last_review     timestamptz
);
CREATE INDEX card_states_due_idx ON card_states (due);

CREATE TABLE reviews (                             -- append-only; lets FSRS re-fit parameters later
  id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  card_id       uuid NOT NULL REFERENCES cards(id) ON DELETE CASCADE,
  rating        smallint NOT NULL CHECK (rating BETWEEN 1 AND 4),
  reviewed_at   timestamptz NOT NULL DEFAULT now(),
  duration_ms   integer,
  state_before  jsonb NOT NULL
);
CREATE INDEX reviews_card_idx ON reviews (card_id, reviewed_at);

CREATE TABLE practice_attempts (                   -- checks, exercises, placement answers
  id                uuid PRIMARY KEY,
  space_id          uuid NOT NULL REFERENCES spaces(id) ON DELETE CASCADE,
  practice_item_id  uuid REFERENCES practice_items(id) ON DELETE SET NULL,
  space_concept_id  uuid NOT NULL REFERENCES space_concepts(id),
  answer            jsonb NOT NULL,
  correct           boolean,                         -- null for open exercises
  feedback          jsonb,                           -- AI feedback (labelled interpretation)
  created_at        timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE lesson_progress (
  space_id          uuid NOT NULL REFERENCES spaces(id) ON DELETE CASCADE,
  lesson_id         uuid NOT NULL REFERENCES lessons(id) ON DELETE CASCADE,
  status            progress_status NOT NULL DEFAULT 'not_started',
  started_at        timestamptz,
  completed_at      timestamptz,
  PRIMARY KEY (space_id, lesson_id)
);

CREATE TABLE concept_mastery (                     -- derived; recomputed after reviews/attempts
  space_concept_id  uuid PRIMARY KEY REFERENCES space_concepts(id) ON DELETE CASCADE,
  mastery           real NOT NULL CHECK (mastery BETWEEN 0 AND 1),
  evidence_count    integer NOT NULL,
  known_by_learner  boolean NOT NULL DEFAULT false,   -- self-declared or placement
  updated_at        timestamptz NOT NULL DEFAULT now()
);
```

`lesson_progress` references a curriculum-versioned lesson; on rebuild, NestJS carries progress over to the new lessons that teach the same `space_concepts` (a lesson is "completed" if all its primary concepts were completed before).

### 3.9 Ask (N) and operations (P)

- `conversations` (space-scoped) and `messages` (role, content, citations jsonb resolved to blocks, grounding label) as in the reference.
- `llm_calls` as in the reference (task, provider, model, prompt version, tokens, latency, cache hit, status), plus `task` and `provider` columns for routing (ADR-007), and `job_id` + `stage` so a stage's cost is one query. Never stores prompt text, only hashes (`cache_key`). Written outside the stage transaction, so failed attempts are logged too.

---

## 4. Key queries

**Hard gate: every citation in a curriculum resolves to a page and a region** (runs in `publish`; must return zero rows):

```sql
SELECT lc.lesson_id, lc.marker
FROM lesson_citations lc
JOIN lessons l   ON l.id = lc.lesson_id
JOIN modules m   ON m.id = l.module_id
JOIN source_blocks b1 ON b1.id = lc.block_from
JOIN source_blocks b2 ON b2.id = lc.block_to
WHERE m.curriculum_id = $1
  AND ( b1.source_id <> b2.source_id
     OR b1.job_id    <> b2.job_id
     OR b2.ordinal   <  b1.ordinal
     OR jsonb_array_length(b1.bboxes) = 0
     OR b1.job_id NOT IN (SELECT unnest(g.source_job_ids)
                          FROM curricula c JOIN knowledge_graphs g ON g.id = c.graph_id
                          WHERE c.id = $1) );
```

**Hybrid retrieval** over the space's active source versions: as in the reference (dense top-k + `ts_rank` top-k, fused with RRF in SQL or Python), with `job_id = ANY($source_job_ids)`.

**Review queue:** `card_states.due <= now()` joined to non-suspended cards of the space, interleaved by module in the application layer.

---

## 5. Write ownership and roles

| Role     | Writes                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     | Reads                                  |
| -------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------- |
| `lp_api` | users, refresh_tokens, spaces, learner_profiles, plan_edits, sources (create/status), space_sources, upload_sessions, processing_jobs (create/cancel), cards, card_states, reviews, practice_attempts, lesson_progress, concept_mastery, conversations, messages                                                                                                                                                                                                                                                           | everything                             |
| `lp_ai`  | sources (probe metadata), processing_stages, processing_jobs (status), source_pages, source_sections, source_blocks, source_index_terms, source_chunks, claims, claim_evidence, book_concepts, book_concept_claims, book_concept_edges, space_concepts, knowledge_graphs, concepts, concept_members, concept_edges, concept_syntheses, synthesis_citations, curricula, modules, lessons, lesson_concepts, lesson_citations, practice_items, practice_item_citations, llm_calls; `spaces.status` and `spaces.active_curriculum_id` in `publish` | what it needs for the pipeline and Q&A |

Migrations run as a separate one-shot step with a migration role; neither service runs DDL.

---

## 6. Tables by phase

| Phase | Tables                                                                                                                                                                                                 |
| ----- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| 1     | Extensions only                                                                                                                                                                                        |
| 2     | users (seeded), spaces, learner_profiles, sources, space_sources, upload_sessions, processing_jobs, processing_stages, source_pages, source_sections, source_blocks, source_index_terms, source_chunks |
| 3     | claims, claim_evidence, book_concepts, book_concept_claims, book_concept_edges, llm_calls                                                                                                              |
| 4     | space_concepts, knowledge_graphs, concepts, concept_members, concept_edges, concept_syntheses, synthesis_citations                                                                                     |
| 5     | curricula, modules, lessons, lesson_concepts, lesson_citations, practice_items, practice_item_citations, plan_edits                                                                                    |
| 6     | refresh_tokens (real auth)                                                                                                                                                                             |
| 7     | cards, card_states, reviews, practice_attempts, lesson_progress, concept_mastery                                                                                                                       |
| 8     | conversations, messages                                                                                                                                                                                |
