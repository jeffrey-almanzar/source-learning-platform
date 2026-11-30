import { ConflictException, Inject, Injectable, Logger, NotFoundException } from '@nestjs/common';
import { and, asc, desc, eq, inArray, isNull, or, sql } from 'drizzle-orm';
import { v7 as uuidv7 } from 'uuid';
import { PIPELINE_VERSION } from '../contracts/generated/pipeline.js';
import { DB, type Database } from '../db/db.module.js';
import { processingJobs, processingStages, sources, spaces } from '../db/schema/index.js';
import {
  type JobSubject,
  type JobType,
  stagePayload,
  stagesFor,
  type StageName,
} from './domain/pipeline.js';
import type { JobSnapshot } from './domain/reconcile.js';
import { QueueProducer } from './queue.producer.js';

/** A transaction or the root database handle. */
export type Tx = Database | Parameters<Parameters<Database['transaction']>[0]>[0];

type JobRow = typeof processingJobs.$inferSelect;
type StageRow = typeof processingStages.$inferSelect;

export type JobView = {
  id: string;
  jobType: JobType;
  sourceId: string | null;
  spaceId: string | null;
  status: JobRow['status'];
  currentStage: string | null;
  errorCode: string | null;
  errorMessage: string | null;
  queuedAt: Date;
  startedAt: Date | null;
  finishedAt: Date | null;
  stages: {
    stage: string;
    status: StageRow['status'];
    run: number;
    attempt: number;
    progress: number;
    startedAt: Date | null;
    finishedAt: Date | null;
    durationMs: number | null;
    errorCode: string | null;
    errorMessage: string | null;
    metrics: unknown;
  }[];
};

const isUniqueViolation = (e: unknown, constraint: string): boolean => {
  const err = (e as { cause?: unknown }).cause ?? e;
  return (
    typeof err === 'object' &&
    err !== null &&
    (err as { code?: string }).code === '23505' &&
    (err as { constraint?: string }).constraint === constraint
  );
};

const ACTIVE_CONSTRAINTS = [
  'processing_jobs_one_active_source_idx',
  'processing_jobs_one_active_curriculum_idx',
];

/** The subject columns of a job row, as a JobSubject. */
export function subjectOf(
  job: Pick<JobRow, 'jobType' | 'sourceId' | 'spaceId' | 'lessonId'>,
): JobSubject {
  switch (job.jobType) {
    case 'source':
      return { jobType: 'source', sourceId: job.sourceId! };
    case 'curriculum':
      return { jobType: 'curriculum', spaceId: job.spaceId! };
    case 'lesson':
      return { jobType: 'lesson', spaceId: job.spaceId!, lessonId: job.lessonId! };
  }
}

/**
 * Job lifecycle shared by the three job types (ARCHITECTURE §6): creation (idempotent), kick-off,
 * retry from the failed stage, cooperative cancellation, and the reads the UI and reconciler need.
 */
@Injectable()
export class ProcessingService {
  private readonly logger = new Logger(ProcessingService.name);

  constructor(
    @Inject(DB) private readonly db: Database,
    private readonly queue: QueueProducer,
  ) {}

  /**
   * Creates a job and its stage rows inside the caller's transaction, idempotent per
   * (job type, idempotency key). The caller must call `kickOff` *after* committing, so workers
   * never see a job that might still roll back. Returns `created: false` for a repeated key.
   */
  async createJob(
    tx: Tx,
    input: { subject: JobSubject; requestedBy: string; idempotencyKey: string },
  ): Promise<{ jobId: string; created: boolean }> {
    const { subject } = input;
    const existing = await this.jobByIdempotencyKey(subject.jobType, input.idempotencyKey, tx);
    if (existing) return { jobId: existing, created: false };

    const stages = stagesFor(subject.jobType);
    const jobId = uuidv7();
    try {
      // Savepoint, so a constraint violation doesn't abort the caller's whole transaction.
      await tx.transaction(async (sp) => {
        await sp.insert(processingJobs).values({
          id: jobId,
          jobType: subject.jobType,
          sourceId: subject.jobType === 'source' ? subject.sourceId : null,
          spaceId: subject.jobType === 'source' ? null : subject.spaceId,
          lessonId: subject.jobType === 'lesson' ? subject.lessonId : null,
          requestedBy: input.requestedBy,
          idempotencyKey: input.idempotencyKey,
          pipelineVersion: PIPELINE_VERSION,
          config: { stages: stages.map((s) => s.name) },
        });
        await sp
          .insert(processingStages)
          .values(stages.map((s, position) => ({ id: uuidv7(), jobId, stage: s.name, position })));
      });
    } catch (error) {
      if (ACTIVE_CONSTRAINTS.some((c) => isUniqueViolation(error, c))) {
        throw new ConflictException(`this ${subject.jobType} already has a job in progress`);
      }
      if (isUniqueViolation(error, 'processing_jobs_idempotency_idx')) {
        const row = await this.jobByIdempotencyKey(subject.jobType, input.idempotencyKey, tx);
        if (row) return { jobId: row, created: false };
      }
      throw error;
    }
    return { jobId, created: true };
  }

  /**
   * Enqueues the first pending stage. Safe to call repeatedly. If it fails (Redis down), the job
   * stays queued and the reconciler enqueues it later, so callers only log errors.
   */
  async kickOff(jobId: string): Promise<void> {
    const job = await this.snapshot(jobId);
    const next = job?.stages.find((s) => s.status === 'pending');
    if (!job || !next) return;
    try {
      await this.queue.enqueue(stagePayload(jobId, job.subject, next.stage, next.run));
    } catch (error) {
      this.logger.error({ err: error, jobId }, 'enqueue failed; the reconciler will retry');
    }
  }

  /** Retry a failed job from its failed stage (earlier stages' results are kept). */
  async retry(jobId: string, ownerId: string): Promise<JobView> {
    await this.db.transaction(async (tx) => {
      const job = await this.lockOwnedJob(tx, jobId, ownerId);
      if (job.status !== 'failed') {
        throw new ConflictException(`only failed jobs can be retried (job is ${job.status})`);
      }
      const [failed] = await tx
        .select()
        .from(processingStages)
        .where(and(eq(processingStages.jobId, jobId), eq(processingStages.status, 'failed')))
        .orderBy(asc(processingStages.position))
        .limit(1);
      if (failed) {
        // A new run gets a new BullMQ job id; the failed run's history stays in Redis.
        await tx
          .update(processingStages)
          .set({
            status: 'pending',
            run: failed.run + 1,
            attempt: 0,
            progress: 0,
            errorCode: null,
            errorMessage: null,
            finishedAt: null,
          })
          .where(eq(processingStages.id, failed.id));
      }
      try {
        await tx
          .update(processingJobs)
          .set({
            status: 'queued',
            errorCode: null,
            errorMessage: null,
            finishedAt: null,
            updatedAt: new Date(),
          })
          .where(eq(processingJobs.id, jobId));
      } catch (error) {
        if (ACTIVE_CONSTRAINTS.some((c) => isUniqueViolation(error, c))) {
          throw new ConflictException('another job for this subject is in progress');
        }
        throw error;
      }
      if (job.jobType === 'source' && job.sourceId) {
        await tx
          .update(sources)
          .set({ status: 'processing', updatedAt: new Date() })
          .where(and(eq(sources.id, job.sourceId), sql`${sources.activeJobId} IS NULL`));
      }
    });
    await this.kickOff(jobId);
    return this.getJobForOwner(jobId, ownerId);
  }

  /** Cooperative cancellation: queued jobs stop immediately; running ones at the next checkpoint. */
  async cancel(jobId: string, ownerId: string): Promise<JobView> {
    await this.db.transaction(async (tx) => {
      const job = await this.lockOwnedJob(tx, jobId, ownerId);
      if (job.status !== 'queued' && job.status !== 'running') {
        throw new ConflictException(`job is already ${job.status}`);
      }
      const now = new Date();
      const started = await tx
        .select({ id: processingStages.id })
        .from(processingStages)
        .where(
          and(
            eq(processingStages.jobId, jobId),
            inArray(processingStages.status, ['running', 'succeeded']),
          ),
        )
        .limit(1);
      if (started.length === 0) {
        await tx
          .update(processingJobs)
          .set({ status: 'cancelled', cancelRequestedAt: now, finishedAt: now, updatedAt: now })
          .where(eq(processingJobs.id, jobId));
        await this.settleSubjectAfterJob(tx, job, 'cancelled');
      } else {
        await tx
          .update(processingJobs)
          .set({ cancelRequestedAt: now, updatedAt: now })
          .where(eq(processingJobs.id, jobId));
      }
    });
    return this.getJobForOwner(jobId, ownerId);
  }

  /** Reconciler repair: mark a stage and its job failed, and settle the subject's status. */
  async failStage(
    jobId: string,
    stageId: string,
    errorCode: string,
    message: string,
  ): Promise<void> {
    await this.db.transaction(async (tx) => {
      const now = new Date();
      await tx
        .update(processingStages)
        .set({ status: 'failed', errorCode, errorMessage: message, finishedAt: now })
        .where(
          and(
            eq(processingStages.id, stageId),
            inArray(processingStages.status, ['pending', 'running', 'failed']),
          ),
        );
      const [job] = await tx
        .update(processingJobs)
        .set({
          status: 'failed',
          errorCode,
          errorMessage: message,
          finishedAt: now,
          updatedAt: now,
        })
        .where(
          and(eq(processingJobs.id, jobId), inArray(processingJobs.status, ['queued', 'running'])),
        )
        .returning();
      if (job) await this.settleSubjectAfterJob(tx, job, 'failed');
    });
  }

  /** A source keeps serving its previous version if a reprocess fails or is cancelled. */
  private async settleSubjectAfterJob(
    tx: Tx,
    job: Pick<JobRow, 'jobType' | 'sourceId'>,
    outcome: 'failed' | 'cancelled',
  ): Promise<void> {
    if (job.jobType !== 'source' || !job.sourceId) return;
    await tx
      .update(sources)
      .set({
        status: sql`CASE WHEN ${sources.activeJobId} IS NOT NULL THEN 'ready'::source_status
                         ELSE ${outcome === 'failed' ? 'failed' : 'uploaded'}::source_status END`,
        updatedAt: new Date(),
      })
      .where(eq(sources.id, job.sourceId));
  }

  /** Locks a job the user owns (through its source or space). */
  private async lockOwnedJob(tx: Tx, jobId: string, ownerId: string) {
    const [job] = await tx
      .select({
        id: processingJobs.id,
        status: processingJobs.status,
        jobType: processingJobs.jobType,
        sourceId: processingJobs.sourceId,
      })
      .from(processingJobs)
      .leftJoin(sources, eq(sources.id, processingJobs.sourceId))
      .leftJoin(spaces, eq(spaces.id, processingJobs.spaceId))
      .where(and(eq(processingJobs.id, jobId), this.ownedBy(ownerId)))
      .for('update', { of: processingJobs });
    if (!job) throw new NotFoundException('job not found');
    return job;
  }

  private ownedBy(ownerId: string) {
    return or(
      and(eq(sources.ownerId, ownerId), isNull(sources.deletedAt)),
      and(eq(spaces.ownerId, ownerId), isNull(spaces.deletedAt)),
    );
  }

  // ------------------------------------------------------------------ reads

  async getJobForOwner(jobId: string, ownerId: string): Promise<JobView> {
    const [row] = await this.db
      .select({ job: processingJobs })
      .from(processingJobs)
      .leftJoin(sources, eq(sources.id, processingJobs.sourceId))
      .leftJoin(spaces, eq(spaces.id, processingJobs.spaceId))
      .where(and(eq(processingJobs.id, jobId), this.ownedBy(ownerId)));
    if (!row) throw new NotFoundException('job not found');
    return this.toView(row.job);
  }

  /** The job to show for a source: the in-progress one if any, otherwise the most recent. */
  async currentJobForSource(sourceId: string): Promise<JobView | null> {
    const [job] = await this.db
      .select()
      .from(processingJobs)
      .where(and(eq(processingJobs.jobType, 'source'), eq(processingJobs.sourceId, sourceId)))
      .orderBy(
        sql`CASE WHEN ${processingJobs.status} IN ('queued','running') THEN 0 ELSE 1 END`,
        desc(processingJobs.createdAt),
      )
      .limit(1);
    return job ? this.toView(job) : null;
  }

  async snapshot(jobId: string): Promise<(JobSnapshot & { subject: JobSubject }) | null> {
    const [job] = await this.db.select().from(processingJobs).where(eq(processingJobs.id, jobId));
    if (!job) return null;
    const stages = await this.db
      .select()
      .from(processingStages)
      .where(eq(processingStages.jobId, jobId))
      .orderBy(asc(processingStages.position));
    return {
      id: job.id,
      status: job.status,
      cancelRequested: job.cancelRequestedAt !== null,
      subject: subjectOf(job),
      stages: stages.map((s) => ({
        id: s.id,
        stage: s.stage as StageName,
        position: s.position,
        status: s.status,
        run: s.run,
        heartbeatAt: s.heartbeatAt,
        errorCode: s.errorCode,
      })),
    };
  }

  async jobByIdempotencyKey(
    jobType: JobType,
    idempotencyKey: string,
    tx: Tx = this.db,
  ): Promise<string | null> {
    const [row] = await tx
      .select({ id: processingJobs.id })
      .from(processingJobs)
      .where(
        and(eq(processingJobs.jobType, jobType), eq(processingJobs.idempotencyKey, idempotencyKey)),
      );
    return row?.id ?? null;
  }

  async activeJobIds(limit = 500): Promise<string[]> {
    const rows = await this.db
      .select({ id: processingJobs.id })
      .from(processingJobs)
      .where(inArray(processingJobs.status, ['queued', 'running']))
      .orderBy(asc(processingJobs.queuedAt))
      .limit(limit);
    return rows.map((r) => r.id);
  }

  private async toView(job: JobRow): Promise<JobView> {
    const stages = await this.db
      .select()
      .from(processingStages)
      .where(eq(processingStages.jobId, job.id))
      .orderBy(asc(processingStages.position));
    return {
      id: job.id,
      jobType: job.jobType,
      sourceId: job.sourceId,
      spaceId: job.spaceId,
      status: job.status,
      currentStage: job.currentStage,
      errorCode: job.errorCode,
      errorMessage: job.errorMessage,
      queuedAt: job.queuedAt,
      startedAt: job.startedAt,
      finishedAt: job.finishedAt,
      stages: stages.map((s) => ({
        stage: s.stage,
        status: s.status,
        run: s.run,
        attempt: s.attempt,
        progress: s.progress,
        startedAt: s.startedAt,
        finishedAt: s.finishedAt,
        durationMs: s.durationMs,
        errorCode: s.errorCode,
        errorMessage: s.errorMessage,
        metrics: s.metrics,
      })),
    };
  }
}
