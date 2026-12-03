/**
 * Drizzle table definitions: the single source of truth for the schema (ADR-027).
 * `pnpm db:generate` turns changes into reviewable SQL in ./drizzle.
 * The full target schema, and the phase each table arrives in: docs/DATABASE_SCHEMA.md.
 *
 * Write ownership (ADR-003, enforced by DB grants in the migrations):
 *   N = NestJS (group role lp_api_rw), P = Python AI service (group role lp_ai_rw).
 */
import { sql } from 'drizzle-orm';
import {
  bigint,
  boolean,
  check,
  customType,
  index,
  integer,
  jsonb,
  pgEnum,
  pgTable,
  primaryKey,
  real,
  smallint,
  text,
  timestamp,
  uniqueIndex,
  uuid,
} from 'drizzle-orm/pg-core';

const citext = customType<{ data: string }>({ dataType: () => 'citext' });
const bytea = customType<{ data: Buffer }>({ dataType: () => 'bytea' });
const tsvector = customType<{ data: string }>({ dataType: () => 'tsvector' });
/** pgvector column; 1024 dimensions = Qwen3-Embedding-0.6B (ADR-008). */
const vector1024 = customType<{ data: number[] }>({ dataType: () => 'vector(1024)' });
const ts = (name: string) => timestamp(name, { withTimezone: true, mode: 'date' });
const createdAt = () => ts('created_at').notNull().defaultNow();
const updatedAt = () => ts('updated_at').notNull().defaultNow();

// ---------------------------------------------------------------- enums
export const userRole = pgEnum('user_role', ['user', 'admin']);
export const sourceFormat = pgEnum('source_format', ['pdf', 'epub', 'markdown', 'text']);
export const sourceStatus = pgEnum('source_status', [
  'uploading',
  'uploaded',
  'processing',
  'ready',
  'failed',
]);
export const spaceStatus = pgEnum('space_status', ['draft', 'building', 'ready', 'stale']);
export const depthLevel = pgEnum('depth_level', ['overview', 'working', 'deep']);
export const uploadStatus = pgEnum('upload_status', [
  'in_progress',
  'completed',
  'aborted',
  'expired',
]);
export const jobType = pgEnum('job_type', ['source', 'curriculum', 'lesson']);
export const jobStatus = pgEnum('job_status', [
  'queued',
  'running',
  'succeeded',
  'failed',
  'cancelled',
]);
export const stageStatus = pgEnum('stage_status', [
  'pending',
  'running',
  'succeeded',
  'failed',
  'skipped',
]);
export const blockKind = pgEnum('block_kind', [
  'paragraph',
  'heading',
  'list_item',
  'table',
  'figure',
  'caption',
  'footnote',
  'quote',
  'code',
  'equation',
  'sidebar',
]);
export const sectionRole = pgEnum('section_role', [
  'front_matter',
  'body',
  'back_matter',
  'index',
  'bibliography',
]);
export const conceptKind = pgEnum('concept_kind', [
  'concept',
  'framework',
  'technique',
  'principle',
  'metric',
  'term',
]);
export const claimType = pgEnum('claim_type', [
  'definition',
  'principle',
  'recommendation',
  'evidence',
  'example',
  'warning',
  'comparison',
]);
export const grounding = pgEnum('grounding', ['stated', 'synthesis', 'interpretation']);
export const edgeKind = pgEnum('edge_kind', [
  'prerequisite',
  'part_of',
  'example_of',
  'contrasts_with',
  'related',
]);

// ---------------------------------------------------------------- identity (N)
export const users = pgTable('users', {
  id: uuid('id').primaryKey(),
  email: citext('email').notNull().unique(),
  // Null until real auth lands (Phase 6, ADR-026): a null hash can never authenticate.
  passwordHash: text('password_hash'),
  displayName: text('display_name'),
  role: userRole('role').notNull().default('user'),
  createdAt: createdAt(),
  updatedAt: updatedAt(),
});

// ---------------------------------------------------------------- spaces (N)
export const spaces = pgTable(
  'spaces',
  {
    id: uuid('id').primaryKey(),
    ownerId: uuid('owner_id')
      .notNull()
      .references(() => users.id, { onDelete: 'cascade' }),
    title: text('title').notNull(),
    status: spaceStatus('status').notNull().default('draft'),
    activeCurriculumId: uuid('active_curriculum_id'), // FK arrives with curricula (Phase 5)
    /** Tasks allowed to use a hosted model for this space (ADR-007); empty = all local. */
    hostedTasks: text('hosted_tasks')
      .array()
      .notNull()
      .default(sql`'{}'::text[]`),
    createdAt: createdAt(),
    updatedAt: updatedAt(),
    deletedAt: ts('deleted_at'),
  },
  (t) => [
    index('spaces_owner_idx')
      .on(t.ownerId, t.id.desc())
      .where(sql`${t.deletedAt} IS NULL`),
  ],
);

/** Immutable versions: a profile change inserts a new row (CURRICULUM_DESIGN §5). */
export const learnerProfiles = pgTable(
  'learner_profiles',
  {
    id: uuid('id').primaryKey(),
    spaceId: uuid('space_id')
      .notNull()
      .references(() => spaces.id, { onDelete: 'cascade' }),
    version: integer('version').notNull(),
    goal: text('goal').notNull(),
    priorKnowledge: text('prior_knowledge'),
    depth: depthLevel('depth').notNull().default('working'),
    minutesPerWeek: integer('minutes_per_week'),
    createdAt: createdAt(),
  },
  (t) => [uniqueIndex('learner_profiles_space_version_idx').on(t.spaceId, t.version)],
);

// ---------------------------------------------------------------- sources & uploads (N; P writes probe columns)
export const sources = pgTable(
  'sources',
  {
    id: uuid('id').primaryKey(),
    ownerId: uuid('owner_id')
      .notNull()
      .references(() => users.id, { onDelete: 'cascade' }),
    title: text('title').notNull(),
    authors: text('authors').array(),
    format: sourceFormat('format').notNull(),
    status: sourceStatus('status').notNull().default('uploading'),
    originalFilename: text('original_filename'),
    storageKey: text('storage_key'),
    sizeBytes: bigint('size_bytes', { mode: 'number' }),
    /** Client-declared at upload start (dedupe), verified by `probe` (P). */
    checksumSha256: bytea('checksum_sha256'),
    // Populated by `probe` (P)
    pageCount: integer('page_count'),
    language: text('language'),
    pdfMetadata: jsonb('pdf_metadata'),
    activeJobId: uuid('active_job_id'), // FK added in SQL (circular with processing_jobs)
    createdAt: createdAt(),
    updatedAt: updatedAt(),
    deletedAt: ts('deleted_at'),
  },
  (t) => [
    // ADR-023: one source per file per user, reused across spaces
    uniqueIndex('sources_owner_checksum_idx')
      .on(t.ownerId, t.checksumSha256)
      .where(sql`${t.deletedAt} IS NULL AND ${t.checksumSha256} IS NOT NULL`),
    index('sources_owner_idx')
      .on(t.ownerId, t.id.desc())
      .where(sql`${t.deletedAt} IS NULL`),
    check('sources_size_nonneg', sql`${t.sizeBytes} >= 0`),
  ],
);

export const spaceSources = pgTable(
  'space_sources',
  {
    spaceId: uuid('space_id')
      .notNull()
      .references(() => spaces.id, { onDelete: 'cascade' }),
    sourceId: uuid('source_id')
      .notNull()
      .references(() => sources.id, { onDelete: 'cascade' }),
    addedAt: ts('added_at').notNull().defaultNow(),
  },
  (t) => [
    primaryKey({ columns: [t.spaceId, t.sourceId] }),
    index('space_sources_source_idx').on(t.sourceId),
  ],
);

export const uploadSessions = pgTable(
  'upload_sessions',
  {
    id: uuid('id').primaryKey(),
    sourceId: uuid('source_id')
      .notNull()
      .references(() => sources.id, { onDelete: 'cascade' }),
    s3UploadId: text('s3_upload_id').notNull(),
    storageKey: text('storage_key').notNull(),
    partSizeBytes: integer('part_size_bytes').notNull(),
    totalParts: integer('total_parts').notNull(),
    status: uploadStatus('status').notNull().default('in_progress'),
    expiresAt: ts('expires_at').notNull(),
    completedAt: ts('completed_at'),
    createdAt: createdAt(),
  },
  (t) => [
    uniqueIndex('upload_sessions_one_active_idx')
      .on(t.sourceId)
      .where(sql`${t.status} = 'in_progress'`),
    index('upload_sessions_expiry_idx')
      .on(t.expiresAt)
      .where(sql`${t.status} = 'in_progress'`),
    check('upload_sessions_parts_range', sql`${t.totalParts} BETWEEN 1 AND 10000`),
  ],
);

// ---------------------------------------------------------------- processing (N creates; P transitions)
export const processingJobs = pgTable(
  'processing_jobs',
  {
    id: uuid('id').primaryKey(),
    jobType: jobType('job_type').notNull(),
    sourceId: uuid('source_id').references(() => sources.id, { onDelete: 'cascade' }),
    spaceId: uuid('space_id').references(() => spaces.id, { onDelete: 'cascade' }),
    lessonId: uuid('lesson_id'), // FK arrives with lessons (Phase 5)
    requestedBy: uuid('requested_by').references(() => users.id, { onDelete: 'set null' }),
    idempotencyKey: text('idempotency_key').notNull(),
    /** Fingerprint of stages, parser and model routing, recorded with the results. */
    pipelineVersion: text('pipeline_version').notNull(),
    config: jsonb('config').notNull(),
    status: jobStatus('status').notNull().default('queued'),
    currentStage: text('current_stage'),
    cancelRequestedAt: ts('cancel_requested_at'),
    errorCode: text('error_code'),
    errorMessage: text('error_message'),
    queuedAt: ts('queued_at').notNull().defaultNow(),
    startedAt: ts('started_at'),
    finishedAt: ts('finished_at'),
    createdAt: createdAt(),
    updatedAt: updatedAt(),
  },
  (t) => [
    uniqueIndex('processing_jobs_idempotency_idx').on(t.jobType, t.idempotencyKey),
    // At most one active source job per source, one active curriculum job per space
    uniqueIndex('processing_jobs_one_active_source_idx')
      .on(t.sourceId)
      .where(sql`${t.jobType} = 'source' AND ${t.status} IN ('queued', 'running')`),
    uniqueIndex('processing_jobs_one_active_curriculum_idx')
      .on(t.spaceId)
      .where(sql`${t.jobType} = 'curriculum' AND ${t.status} IN ('queued', 'running')`),
    index('processing_jobs_source_idx').on(t.sourceId, t.createdAt.desc()),
    index('processing_jobs_active_idx')
      .on(t.status)
      .where(sql`${t.status} IN ('queued', 'running')`),
    check(
      'processing_jobs_subject',
      sql`(${t.jobType} = 'source' AND ${t.sourceId} IS NOT NULL AND ${t.spaceId} IS NULL)
        OR (${t.jobType} = 'curriculum' AND ${t.spaceId} IS NOT NULL AND ${t.sourceId} IS NULL)
        OR (${t.jobType} = 'lesson' AND ${t.spaceId} IS NOT NULL AND ${t.lessonId} IS NOT NULL)`,
    ),
  ],
);

export const processingStages = pgTable(
  'processing_stages',
  {
    id: uuid('id').primaryKey(),
    jobId: uuid('job_id')
      .notNull()
      .references(() => processingJobs.id, { onDelete: 'cascade' }),
    /** Validated against the job type's stage list (packages/contracts/pipeline.json). */
    stage: text('stage').notNull(),
    position: smallint('position').notNull(),
    status: stageStatus('status').notNull().default('pending'),
    run: smallint('run').notNull().default(1), // incremented by manual retry; part of the BullMQ jobId
    attempt: smallint('attempt').notNull().default(0),
    progress: smallint('progress').notNull().default(0),
    heartbeatAt: ts('heartbeat_at'),
    startedAt: ts('started_at'),
    finishedAt: ts('finished_at'),
    durationMs: integer('duration_ms'),
    errorCode: text('error_code'),
    errorMessage: text('error_message'),
    metrics: jsonb('metrics'),
    outputPrefix: text('output_prefix'),
  },
  (t) => [
    uniqueIndex('processing_stages_job_stage_idx').on(t.jobId, t.stage),
    index('processing_stages_running_idx')
      .on(t.heartbeatAt)
      .where(sql`${t.status} = 'running'`),
    check('processing_stages_progress_range', sql`${t.progress} BETWEEN 0 AND 100`),
  ],
);

// ---------------------------------------------------------------- parse artifacts (P)
export const sourcePages = pgTable(
  'source_pages',
  {
    jobId: uuid('job_id')
      .notNull()
      .references(() => processingJobs.id, { onDelete: 'cascade' }),
    /** 0-based position in the PDF (what the viewer opens). */
    pageIndex: integer('page_index').notNull(),
    /** The printed page number readers see: '71', 'xiv'. */
    pageLabel: text('page_label'),
    widthPt: real('width_pt').notNull(),
    heightPt: real('height_pt').notNull(),
    hasTextLayer: boolean('has_text_layer').notNull(),
    ocrUsed: boolean('ocr_used').notNull().default(false),
    ocrConfidence: real('ocr_confidence'),
    parseStatus: text('parse_status').notNull().default('ok'),
  },
  (t) => [
    primaryKey({ columns: [t.jobId, t.pageIndex] }),
    check('source_pages_parse_status', sql`${t.parseStatus} IN ('ok', 'partial', 'failed')`),
  ],
);

export const sourceSections = pgTable(
  'source_sections',
  {
    id: uuid('id').primaryKey(),
    jobId: uuid('job_id')
      .notNull()
      .references(() => processingJobs.id, { onDelete: 'cascade' }),
    sourceId: uuid('source_id')
      .notNull()
      .references(() => sources.id, { onDelete: 'cascade' }),
    parentId: uuid('parent_id'),
    ordinal: integer('ordinal').notNull(),
    level: smallint('level').notNull(),
    title: text('title').notNull(),
    path: text('path').array().notNull(),
    role: sectionRole('role').notNull().default('body'),
    pageStart: integer('page_start').notNull(),
    pageEnd: integer('page_end').notNull(),
  },
  (t) => [uniqueIndex('source_sections_job_ordinal_idx').on(t.jobId, t.ordinal)],
);

/** The atomic citable unit (ADR-012). */
export const sourceBlocks = pgTable(
  'source_blocks',
  {
    id: bigint('id', { mode: 'number' }).primaryKey().generatedAlwaysAsIdentity(),
    jobId: uuid('job_id')
      .notNull()
      .references(() => processingJobs.id, { onDelete: 'cascade' }),
    sourceId: uuid('source_id')
      .notNull()
      .references(() => sources.id, { onDelete: 'cascade' }),
    sectionId: uuid('section_id')
      .notNull()
      .references(() => sourceSections.id, { onDelete: 'cascade' }),
    ordinal: integer('ordinal').notNull(),
    kind: blockKind('kind').notNull(),
    text: text('text').notNull(),
    pageStart: integer('page_start').notNull(),
    pageEnd: integer('page_end').notNull(),
    pageLabel: text('page_label'),
    /** [{page, x0, y0, x1, y1}] in PDF points, top-left origin. */
    bboxes: jsonb('bboxes').notNull(),
    locator: jsonb('locator'),
    tokenCount: integer('token_count').notNull(),
    ocr: boolean('ocr').notNull().default(false),
    ocrConfidence: real('ocr_confidence'),
    footnoteOf: bigint('footnote_of', { mode: 'number' }),
  },
  (t) => [
    uniqueIndex('source_blocks_job_ordinal_idx').on(t.jobId, t.ordinal),
    index('source_blocks_section_idx').on(t.sectionId, t.ordinal),
    check('source_blocks_page_order', sql`${t.pageEnd} >= ${t.pageStart}`),
  ],
);

export const sourceIndexTerms = pgTable(
  'source_index_terms',
  {
    jobId: uuid('job_id')
      .notNull()
      .references(() => processingJobs.id, { onDelete: 'cascade' }),
    term: text('term').notNull(),
    pageLabels: text('page_labels').array().notNull(),
  },
  (t) => [primaryKey({ columns: [t.jobId, t.term] })],
);

/** Retrieval chunks (ADR-020): whole blocks inside one section, ~350 tokens. */
export const sourceChunks = pgTable(
  'source_chunks',
  {
    id: bigint('id', { mode: 'number' }).primaryKey().generatedAlwaysAsIdentity(),
    jobId: uuid('job_id')
      .notNull()
      .references(() => processingJobs.id, { onDelete: 'cascade' }),
    sourceId: uuid('source_id')
      .notNull()
      .references(() => sources.id, { onDelete: 'cascade' }),
    sectionId: uuid('section_id')
      .notNull()
      .references(() => sourceSections.id, { onDelete: 'cascade' }),
    ordinal: integer('ordinal').notNull(),
    blockFrom: bigint('block_from', { mode: 'number' }).notNull(),
    blockTo: bigint('block_to', { mode: 'number' }).notNull(),
    text: text('text').notNull(),
    tokenCount: integer('token_count').notNull(),
    embedding: vector1024('embedding'),
    // Your books are English (Phase 0 answer); per-language configs arrive with other languages.
    tsv: tsvector('tsv').generatedAlwaysAs(sql`to_tsvector('english'::regconfig, text)`),
  },
  (t) => [
    uniqueIndex('source_chunks_job_ordinal_idx').on(t.jobId, t.ordinal),
    index('source_chunks_tsv_idx').using('gin', t.tsv),
  ],
);

// ---------------------------------------------------------------- knowledge layer, per book (P)

/**
 * An atomic statement a book makes (CURRICULUM_DESIGN §4.3), written by `extract`. Every claim
 * cites ≥ 1 block of its own source version (hard gate in finalize_source). `support` is the
 * verification score (§7.3); weakly supported claims are kept as `interpretation`.
 */
export const claims = pgTable(
  'claims',
  {
    id: bigint('id', { mode: 'number' }).primaryKey().generatedAlwaysAsIdentity(),
    jobId: uuid('job_id')
      .notNull()
      .references(() => processingJobs.id, { onDelete: 'cascade' }),
    sourceId: uuid('source_id')
      .notNull()
      .references(() => sources.id, { onDelete: 'cascade' }),
    /** Analysis unit and position in its extraction: a stable, deterministic order. */
    unitOrdinal: integer('unit_ordinal').notNull(),
    ordinal: integer('ordinal').notNull(),
    text: text('text').notNull(),
    claimType: claimType('claim_type').notNull(),
    conditions: text('conditions'),
    grounding: grounding('grounding').notNull(),
    support: real('support'),
    embedding: vector1024('embedding'),
  },
  (t) => [
    uniqueIndex('claims_job_order_idx').on(t.jobId, t.unitOrdinal, t.ordinal),
    check('claims_grounding', sql`${t.grounding} IN ('stated', 'interpretation')`),
  ],
);

export const claimEvidence = pgTable(
  'claim_evidence',
  {
    claimId: bigint('claim_id', { mode: 'number' })
      .notNull()
      .references(() => claims.id, { onDelete: 'cascade' }),
    blockId: bigint('block_id', { mode: 'number' })
      .notNull()
      .references(() => sourceBlocks.id, { onDelete: 'cascade' }),
  },
  (t) => [
    primaryKey({ columns: [t.claimId, t.blockId] }),
    index('claim_evidence_block_idx').on(t.blockId),
  ],
);

/** A concept as one book presents it, merged across its chapters by `merge_in_book` (§4.4). */
export const bookConcepts = pgTable(
  'book_concepts',
  {
    id: uuid('id').primaryKey(),
    jobId: uuid('job_id')
      .notNull()
      .references(() => processingJobs.id, { onDelete: 'cascade' }),
    sourceId: uuid('source_id')
      .notNull()
      .references(() => sources.id, { onDelete: 'cascade' }),
    name: text('name').notNull(),
    normalizedName: text('normalized_name').notNull(),
    aliases: text('aliases')
      .array()
      .notNull()
      .default(sql`'{}'::text[]`),
    kind: conceptKind('kind').notNull(),
    salience: real('salience').notNull(),
    /** Above the salience threshold: enters the knowledge graph (Phase 4). */
    inGraph: boolean('in_graph').notNull(),
    /** Where the book introduces it. */
    firstBlockId: bigint('first_block_id', { mode: 'number' }).references(() => sourceBlocks.id, {
      onDelete: 'set null',
    }),
    mentionCount: integer('mention_count').notNull(),
    embedding: vector1024('embedding'),
  },
  (t) => [index('book_concepts_job_idx').on(t.jobId, t.normalizedName)],
);

export const bookConceptClaims = pgTable(
  'book_concept_claims',
  {
    bookConceptId: uuid('book_concept_id')
      .notNull()
      .references(() => bookConcepts.id, { onDelete: 'cascade' }),
    claimId: bigint('claim_id', { mode: 'number' })
      .notNull()
      .references(() => claims.id, { onDelete: 'cascade' }),
    role: claimType('role').notNull(),
  },
  (t) => [
    primaryKey({ columns: [t.bookConceptId, t.claimId] }),
    index('book_concept_claims_claim_idx').on(t.claimId),
  ],
);

/** Relations inside one book (§4.4 step 5); the cross-book graph is built from these in Phase 4. */
export const bookConceptEdges = pgTable(
  'book_concept_edges',
  {
    jobId: uuid('job_id')
      .notNull()
      .references(() => processingJobs.id, { onDelete: 'cascade' }),
    fromId: uuid('from_id')
      .notNull()
      .references(() => bookConcepts.id, { onDelete: 'cascade' }),
    toId: uuid('to_id')
      .notNull()
      .references(() => bookConcepts.id, { onDelete: 'cascade' }),
    kind: edgeKind('kind').notNull(),
    /** Where the edge came from: 'depends_on' (the text treats `to` as known) or 'adjudicated'. */
    origin: text('origin').notNull(),
    weight: real('weight').notNull().default(1),
  },
  (t) => [
    primaryKey({ columns: [t.fromId, t.toId, t.kind] }),
    check('book_concept_edges_no_self', sql`${t.fromId} <> ${t.toId}`),
  ],
);

/**
 * One row per LLM call, cache hits included (ARCHITECTURE §5.5). Hashes only, never prompt text.
 * `task` and `provider` make the per-task routing of ADR-007 measurable.
 */
export const llmCalls = pgTable(
  'llm_calls',
  {
    id: bigint('id', { mode: 'number' }).primaryKey().generatedAlwaysAsIdentity(),
    jobId: uuid('job_id').references(() => processingJobs.id, { onDelete: 'cascade' }),
    stage: text('stage'),
    task: text('task').notNull(),
    provider: text('provider').notNull(),
    model: text('model').notNull(),
    promptVersion: text('prompt_version').notNull(),
    cacheKey: text('cache_key').notNull(),
    cacheHit: boolean('cache_hit').notNull(),
    inputTokens: integer('input_tokens'),
    outputTokens: integer('output_tokens'),
    latencyMs: integer('latency_ms').notNull(),
    validationStatus: text('validation_status').notNull(),
    repairAttempts: smallint('repair_attempts').notNull(),
    error: text('error'),
    traceId: text('trace_id'),
    createdAt: createdAt(),
  },
  (t) => [
    index('llm_calls_job_idx').on(t.jobId, t.stage),
    check(
      'llm_calls_validation_status',
      sql`${t.validationStatus} IN ('valid', 'repaired', 'failed')`,
    ),
  ],
);
