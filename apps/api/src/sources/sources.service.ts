import {
  BadRequestException,
  ConflictException,
  Inject,
  Injectable,
  Logger,
  NotFoundException,
  PayloadTooLargeException,
  UnsupportedMediaTypeException,
} from '@nestjs/common';
import { and, desc, eq, isNull, sql } from 'drizzle-orm';
import { v7 as uuidv7 } from 'uuid';
import { ENV } from '../config/config.module.js';
import type { Env } from '../config/env.js';
import { DB, type Database } from '../db/db.module.js';
import { sources, spaceSources, uploadSessions } from '../db/schema/index.js';
import { type JobView, ProcessingService, type Tx } from '../processing/processing.service.js';
import { MultipartUploadNotFoundError, StorageService } from '../storage/storage.service.js';
import {
  originalStorageKey,
  parseSha256,
  planParts,
  titleFromFilename,
  validateUpload,
} from './domain/upload-policy.js';
import type { CompleteUploadBody, CreateSourceBody } from './sources.schemas.js';

type SourceRow = typeof sources.$inferSelect;

/** Public representation: no storage keys. */
export type SourceView = {
  id: string;
  title: string;
  authors: string[] | null;
  format: SourceRow['format'];
  status: SourceRow['status'];
  originalFilename: string | null;
  sizeBytes: number | null;
  pageCount: number | null;
  activeJobId: string | null;
  createdAt: Date;
  updatedAt: Date;
};

export type UploadSessionView = {
  uploadSessionId: string;
  partSizeBytes: number;
  totalParts: number;
  expiresAt: Date;
};

export const toSourceView = (s: SourceRow): SourceView => ({
  id: s.id,
  title: s.title,
  authors: s.authors,
  format: s.format,
  status: s.status,
  originalFilename: s.originalFilename,
  sizeBytes: s.sizeBytes,
  pageCount: s.pageCount,
  activeJobId: s.activeJobId,
  createdAt: s.createdAt,
  updatedAt: s.updatedAt,
});

/**
 * Sources are owned by a user and shared by any of their spaces (ADR-023). Bytes go straight from
 * the browser to object storage with presigned multipart URLs; the API only coordinates.
 */
@Injectable()
export class SourcesService {
  private readonly logger = new Logger(SourcesService.name);

  constructor(
    @Inject(DB) private readonly db: Database,
    @Inject(ENV) private readonly env: Env,
    private readonly storage: StorageService,
    private readonly processing: ProcessingService,
  ) {}

  /**
   * Adds a file to a space. If the user already has this exact file (same SHA-256), the existing
   * source is attached and nothing is uploaded or processed again; otherwise a multipart upload
   * starts. The caller has already checked that the space belongs to the user.
   */
  async addToSpace(
    spaceId: string,
    ownerId: string,
    body: CreateSourceBody,
  ): Promise<{ source: SourceView; upload: UploadSessionView | null; reused: boolean }> {
    const rejection = validateUpload(body, this.env.MAX_UPLOAD_BYTES);
    if (rejection?.code === 'FILE_TOO_LARGE') throw new PayloadTooLargeException(rejection.message);
    if (rejection?.code === 'UNSUPPORTED_FORMAT')
      throw new UnsupportedMediaTypeException(rejection.message);
    if (rejection) throw new BadRequestException(rejection.message);
    const checksum = parseSha256(body.sha256);
    if (!checksum) throw new BadRequestException('sha256 must be 64 hex characters');

    const [existing] = await this.db
      .select()
      .from(sources)
      .where(
        and(
          eq(sources.ownerId, ownerId),
          eq(sources.checksumSha256, checksum),
          isNull(sources.deletedAt),
        ),
      );

    if (existing && existing.status !== 'failed' && existing.status !== 'uploading') {
      await this.attach(this.db, spaceId, existing.id);
      return { source: toSourceView(existing), upload: null, reused: true };
    }
    if (existing?.status === 'uploading') {
      const [active] = await this.db
        .select()
        .from(uploadSessions)
        .where(
          and(eq(uploadSessions.sourceId, existing.id), eq(uploadSessions.status, 'in_progress')),
        );
      if (active && active.expiresAt > new Date()) {
        // Same file, upload still open: resume it (the browser re-sends the missing parts).
        await this.attach(this.db, spaceId, existing.id);
        return { source: toSourceView(existing), upload: this.sessionView(active), reused: true };
      }
    }

    const sourceId = existing?.id ?? uuidv7();
    const key = originalStorageKey(ownerId, sourceId, body.filename);
    const { partSizeBytes, totalParts } = planParts(body.sizeBytes);
    // External call first: if it fails nothing is written. If the DB write then fails, the orphan
    // multipart upload is cleaned up by the bucket's abort-incomplete-uploads lifecycle rule.
    const s3UploadId = await this.storage.createMultipartUpload(key, 'application/pdf');
    const expiresAt = new Date(Date.now() + this.env.UPLOAD_SESSION_TTL_HOURS * 3_600_000);
    const sessionId = uuidv7();

    const source = await this.db.transaction(async (tx) => {
      let row: SourceRow;
      if (existing) {
        // A failed or abandoned upload of the same file: start over on the same source.
        await tx
          .update(uploadSessions)
          .set({ status: 'aborted' })
          .where(
            and(eq(uploadSessions.sourceId, sourceId), eq(uploadSessions.status, 'in_progress')),
          );
        [row] = (await tx
          .update(sources)
          .set({
            status: 'uploading',
            storageKey: key,
            sizeBytes: body.sizeBytes,
            updatedAt: new Date(),
          })
          .where(eq(sources.id, sourceId))
          .returning()) as [SourceRow];
      } else {
        [row] = (await tx
          .insert(sources)
          .values({
            id: sourceId,
            ownerId,
            title: body.title ?? titleFromFilename(body.filename),
            format: 'pdf',
            status: 'uploading',
            originalFilename: body.filename,
            storageKey: key,
            sizeBytes: body.sizeBytes,
            checksumSha256: checksum,
          })
          .returning()) as [SourceRow];
      }
      await tx.insert(uploadSessions).values({
        id: sessionId,
        sourceId,
        s3UploadId,
        storageKey: key,
        partSizeBytes,
        totalParts,
        expiresAt,
      });
      await this.attach(tx, spaceId, sourceId);
      return row;
    });

    return {
      source: toSourceView(source),
      upload: { uploadSessionId: sessionId, partSizeBytes, totalParts, expiresAt },
      reused: false,
    };
  }

  async signParts(sourceId: string, ownerId: string, partNumbers: number[]) {
    const session = await this.activeSession(sourceId, ownerId);
    const outOfRange = partNumbers.find((n) => n > session.totalParts);
    if (outOfRange) {
      throw new BadRequestException(
        `part ${outOfRange} exceeds the session's ${session.totalParts} parts`,
      );
    }
    const parts = await Promise.all(
      [...new Set(partNumbers)].map(async (partNumber) => ({
        partNumber,
        url: await this.storage.presignPart(session.storageKey, session.s3UploadId, partNumber),
      })),
    );
    return { parts };
  }

  /**
   * Completes the upload and creates the source job, atomically and idempotently: repeating the
   * call (client retry, double click) returns the same job.
   */
  async completeUpload(
    sourceId: string,
    ownerId: string,
    body: CompleteUploadBody,
  ): Promise<{ source: SourceView; job: JobView; created: boolean }> {
    const source = await this.ownedSource(sourceId, ownerId);
    const [session] = await this.db
      .select()
      .from(uploadSessions)
      .where(eq(uploadSessions.sourceId, sourceId))
      .orderBy(desc(uploadSessions.createdAt))
      .limit(1);
    if (!session) throw new NotFoundException('no upload session for this source');
    const idempotencyKey = `upload:${session.id}`;

    if (session.status === 'completed')
      return this.completedResult(sourceId, ownerId, idempotencyKey);
    if (session.status !== 'in_progress')
      throw new ConflictException(`upload session is ${session.status}`);

    const numbers = body.parts.map((p) => p.partNumber);
    const unique = new Set(numbers);
    if (unique.size !== numbers.length) throw new BadRequestException('duplicate part numbers');
    if (unique.size !== session.totalParts || numbers.some((n) => n > session.totalParts)) {
      throw new BadRequestException(
        `expected parts 1..${session.totalParts}, got ${unique.size} parts`,
      );
    }

    try {
      await this.storage.completeMultipartUpload(
        session.storageKey,
        session.s3UploadId,
        body.parts,
      );
    } catch (error) {
      if (error instanceof MultipartUploadNotFoundError) {
        // A concurrent request may have completed it first.
        const [fresh] = await this.db
          .select()
          .from(uploadSessions)
          .where(eq(uploadSessions.id, session.id));
        if (fresh?.status === 'completed')
          return this.completedResult(sourceId, ownerId, idempotencyKey);
        throw new ConflictException('the upload no longer exists in storage; start a new upload');
      }
      throw new BadRequestException(`storage rejected the upload: ${(error as Error).message}`);
    }

    const actualSize = await this.storage.objectSize(session.storageKey);
    if (actualSize !== source.sizeBytes) {
      this.logger.warn(
        { sourceId, declared: source.sizeBytes, actualSize },
        'uploaded size differs from declared size',
      );
    }

    const { jobId, created } = await this.db.transaction(async (tx) => {
      const done = await tx
        .update(uploadSessions)
        .set({ status: 'completed', completedAt: new Date() })
        .where(and(eq(uploadSessions.id, session.id), eq(uploadSessions.status, 'in_progress')))
        .returning({ id: uploadSessions.id });
      await tx
        .update(sources)
        .set({
          status: 'processing',
          sizeBytes: actualSize ?? source.sizeBytes,
          updatedAt: new Date(),
        })
        .where(eq(sources.id, sourceId));
      const result = await this.processing.createJob(tx, {
        subject: { jobType: 'source', sourceId },
        requestedBy: ownerId,
        idempotencyKey,
      });
      return { ...result, created: result.created && done.length > 0 };
    });

    await this.processing.kickOff(jobId);
    return {
      source: toSourceView(await this.ownedSource(sourceId, ownerId)),
      job: await this.processing.getJobForOwner(jobId, ownerId),
      created,
    };
  }

  async abortUpload(sourceId: string, ownerId: string): Promise<SourceView> {
    const session = await this.activeSession(sourceId, ownerId);
    await this.storage.abortMultipartUpload(session.storageKey, session.s3UploadId);
    await this.db.transaction(async (tx) => {
      await tx
        .update(uploadSessions)
        .set({ status: 'aborted' })
        .where(eq(uploadSessions.id, session.id));
      await tx
        .update(sources)
        .set({ status: 'failed', updatedAt: new Date() })
        .where(and(eq(sources.id, sourceId), eq(sources.status, 'uploading')));
    });
    return toSourceView(await this.ownedSource(sourceId, ownerId));
  }

  /** Reprocess a source (new parser version, a fix). Old results stay served until finalize. */
  async reprocess(sourceId: string, ownerId: string, idempotencyKey: string): Promise<JobView> {
    const { jobId, created } = await this.db.transaction(async (tx) => {
      const [source] = await tx
        .select({ status: sources.status })
        .from(sources)
        .where(
          and(eq(sources.id, sourceId), eq(sources.ownerId, ownerId), isNull(sources.deletedAt)),
        )
        .for('update');
      if (!source) throw new NotFoundException('source not found');
      if (source.status === 'uploading')
        throw new ConflictException('the upload has not been completed yet');
      const result = await this.processing.createJob(tx, {
        subject: { jobType: 'source', sourceId },
        requestedBy: ownerId,
        idempotencyKey: `reprocess:${sourceId}:${idempotencyKey}`,
      });
      if (result.created) {
        await tx
          .update(sources)
          .set({ status: 'processing', updatedAt: new Date() })
          .where(and(eq(sources.id, sourceId), sql`${sources.activeJobId} IS NULL`));
      }
      return result;
    });
    if (created) await this.processing.kickOff(jobId);
    return this.processing.getJobForOwner(jobId, ownerId);
  }

  async get(sourceId: string, ownerId: string): Promise<SourceView> {
    return toSourceView(await this.ownedSource(sourceId, ownerId));
  }

  async status(
    sourceId: string,
    ownerId: string,
  ): Promise<{ source: SourceView; job: JobView | null }> {
    const source = await this.ownedSource(sourceId, ownerId);
    return {
      source: toSourceView(source),
      job: await this.processing.currentJobForSource(sourceId),
    };
  }

  /** A short-lived GET URL for the in-app PDF viewer (ADR-028). */
  async viewerUrl(sourceId: string, ownerId: string): Promise<{ url: string; expiresAt: Date }> {
    const source = await this.ownedSource(sourceId, ownerId);
    if (!source.storageKey || source.status === 'uploading') {
      throw new NotFoundException('the upload has not finished');
    }
    const ttl = this.env.VIEWER_URL_TTL_SECONDS;
    return {
      url: await this.storage.presignGet(source.storageKey, ttl),
      expiresAt: new Date(Date.now() + ttl * 1000),
    };
  }

  async ownedSource(sourceId: string, ownerId: string): Promise<SourceRow> {
    const [source] = await this.db
      .select()
      .from(sources)
      .where(
        and(eq(sources.id, sourceId), eq(sources.ownerId, ownerId), isNull(sources.deletedAt)),
      );
    // 404 rather than 403 for other users' sources: don't reveal that the id exists.
    if (!source) throw new NotFoundException('source not found');
    return source;
  }

  // ------------------------------------------------------------------ helpers

  private async attach(tx: Tx, spaceId: string, sourceId: string): Promise<void> {
    await tx.insert(spaceSources).values({ spaceId, sourceId }).onConflictDoNothing();
  }

  private sessionView(s: typeof uploadSessions.$inferSelect): UploadSessionView {
    return {
      uploadSessionId: s.id,
      partSizeBytes: s.partSizeBytes,
      totalParts: s.totalParts,
      expiresAt: s.expiresAt,
    };
  }

  private async activeSession(sourceId: string, ownerId: string) {
    await this.ownedSource(sourceId, ownerId);
    const [session] = await this.db
      .select()
      .from(uploadSessions)
      .where(and(eq(uploadSessions.sourceId, sourceId), eq(uploadSessions.status, 'in_progress')));
    if (!session) throw new ConflictException('there is no upload in progress for this source');
    if (session.expiresAt < new Date())
      throw new ConflictException('the upload session has expired');
    return session;
  }

  private async completedResult(sourceId: string, ownerId: string, idempotencyKey: string) {
    const job = await this.processing.jobByIdempotencyKey('source', idempotencyKey);
    if (!job) throw new ConflictException('upload completed but no processing job exists');
    await this.processing.kickOff(job); // harmless if already enqueued
    return {
      source: toSourceView(await this.ownedSource(sourceId, ownerId)),
      job: await this.processing.getJobForOwner(job, ownerId),
      created: false,
    };
  }
}
