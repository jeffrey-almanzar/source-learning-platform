import { createHash, randomBytes } from 'node:crypto';
import { existsSync } from 'node:fs';
import path from 'node:path';
import type { INestApplication } from '@nestjs/common';
import { Test } from '@nestjs/testing';
import { Queue } from 'bullmq';
import pg from 'pg';
import request from 'supertest';
import type { App } from 'supertest/types.js';

// Env must be in place before AppModule (and its config) is imported.
const envFile = path.resolve(import.meta.dirname, '../../../.env');
if (existsSync(envFile)) process.loadEnvFile(envFile);
process.env.NODE_ENV = 'test'; // disables the reconciler timer; tests call reconcileOnce()
process.env.LOG_LEVEL = 'warn';
process.env.QUEUE_PREFIX = 'bull-test'; // a local worker must never consume test jobs

const { AppModule } = await import('../src/app.module.js');
const { ReconcilerService } = await import('../src/processing/reconciler.service.js');

const MiB = 1024 * 1024;
const SOURCE_STAGES = [
  'probe',
  'parse',
  'segment',
  'embed',
  'extract',
  'merge_in_book',
  'finalize_source',
];

/**
 * Spaces, uploads (dedupe, multipart, completion), source jobs and the reconciler, against real
 * Postgres, Redis and S3-compatible storage. Requires `make infra && make migrate`.
 * Until Phase 6 every request acts as the seeded dev user (ADR-026), so each test uses fresh
 * random bytes (a fresh checksum) and the suite deletes what it created.
 */
describe('Spaces, sources and processing (integration)', () => {
  let app: INestApplication<App>;
  let http: ReturnType<typeof request>;
  let owner: pg.Pool;
  let reconciler: InstanceType<typeof ReconcilerService>;
  let ioQueue: Queue;
  const created = { spaces: [] as string[], sources: [] as string[] };

  beforeAll(async () => {
    owner = new pg.Pool({ connectionString: process.env.MIGRATION_DATABASE_URL, max: 2 });
    const moduleRef = await Test.createTestingModule({ imports: [AppModule] }).compile();
    app = moduleRef.createNestApplication();
    app.enableShutdownHooks();
    await app.init();
    http = request(app.getHttpServer());
    reconciler = app.get(ReconcilerService);
    ioQueue = new Queue('lp-io', {
      connection: { url: process.env.REDIS_URL! },
      prefix: 'bull-test',
    });
  });

  afterAll(async () => {
    // Jobs left "running" in the shared dev database would be re-enqueued by a dev API's reconciler.
    if (created.sources.length)
      await owner.query('DELETE FROM sources WHERE id = ANY($1)', [created.sources]);
    if (created.spaces.length)
      await owner.query('DELETE FROM spaces WHERE id = ANY($1)', [created.spaces]);
    await ioQueue.obliterate({ force: true }).catch(() => undefined);
    await ioQueue.close();
    await app.close();
    await owner.end();
  });

  async function createSpace(): Promise<string> {
    const res = await http
      .post('/v1/spaces')
      .send({
        title: 'Marketing',
        profile: { goal: 'Practical marketing for an early-stage SaaS product.' },
      })
      .expect(201);
    created.spaces.push(res.body.id);
    return res.body.id as string;
  }

  function fakePdf(size: number): { bytes: Buffer; sha256: string } {
    const bytes = Buffer.concat([Buffer.from('%PDF-1.7\n'), randomBytes(size - 9)]);
    return { bytes, sha256: createHash('sha256').update(bytes).digest('hex') };
  }

  async function addSource(spaceId: string, file: { bytes: Buffer; sha256: string }) {
    const res = await http
      .post(`/v1/spaces/${spaceId}/sources`)
      .send({
        filename: 'Book.pdf',
        sizeBytes: file.bytes.length,
        contentType: 'application/pdf',
        sha256: file.sha256,
      })
      .expect(201);
    created.sources.push(res.body.source.id);
    return res.body as {
      source: { id: string; status: string };
      upload: { partSizeBytes: number; totalParts: number } | null;
      reused: boolean;
    };
  }

  /** Uploads every part straight to storage, as the browser does, and returns the ETags. */
  async function uploadParts(
    sourceId: string,
    bytes: Buffer,
    partSize: number,
    totalParts: number,
  ) {
    const numbers = Array.from({ length: totalParts }, (_, i) => i + 1);
    const signed = await http
      .post(`/v1/sources/${sourceId}/upload/parts`)
      .send({ partNumbers: numbers })
      .expect(200);
    return Promise.all(
      (signed.body.parts as { partNumber: number; url: string }[]).map(
        async ({ partNumber, url }) => {
          const chunk = bytes.subarray((partNumber - 1) * partSize, partNumber * partSize);
          const res = await fetch(url, { method: 'PUT', body: new Uint8Array(chunk) });
          expect(res.status).toBe(200);
          return { partNumber, etag: res.headers.get('etag')! };
        },
      ),
    );
  }

  async function uploadedSource(spaceId: string, size = 20 * MiB) {
    const file = fakePdf(size);
    const { source, upload } = await addSource(spaceId, file);
    const parts = await uploadParts(
      source.id,
      file.bytes,
      upload!.partSizeBytes,
      upload!.totalParts,
    );
    const res = await http
      .post(`/v1/sources/${source.id}/upload/complete`)
      .send({ parts })
      .expect(202);
    return { file, sourceId: source.id, jobId: res.body.job.id as string, body: res.body };
  }

  it('creates a space with a versioned learner profile', async () => {
    const spaceId = await createSpace();
    const updated = await http
      .put(`/v1/spaces/${spaceId}/profile`)
      .send({ goal: 'Now: evaluate the marketing agency we hired.', depth: 'overview' })
      .expect(200);
    expect(updated.body).toMatchObject({ version: 2, depth: 'overview' });
    const space = await http.get(`/v1/spaces/${spaceId}`).expect(200);
    expect(space.body).toMatchObject({ status: 'draft', profile: { version: 2 }, sources: [] });
  });

  it('uploads a multi-part PDF straight to storage and creates a source job', async () => {
    const spaceId = await createSpace();
    const { sourceId, jobId, body } = await uploadedSource(spaceId);
    expect(body.source.status).toBe('processing');
    expect(body.job).toMatchObject({ jobType: 'source', sourceId, status: 'queued' });
    expect(body.job.stages.map((s: { stage: string }) => s.stage)).toEqual(SOURCE_STAGES);

    // The first stage is enqueued with its deterministic id.
    const bull = await ioQueue.getJob(`${jobId}.probe.r1`);
    expect(bull?.data).toMatchObject({ jobType: 'source', sourceId, stage: 'probe', run: 1 });

    const space = await http.get(`/v1/spaces/${spaceId}`).expect(200);
    expect(space.body.sources.map((s: { id: string }) => s.id)).toEqual([sourceId]);
  });

  it('completing twice returns the same job (idempotent)', async () => {
    const spaceId = await createSpace();
    const { sourceId, jobId } = await uploadedSource(spaceId, 6 * MiB);
    const again = await http
      .post(`/v1/sources/${sourceId}/upload/complete`)
      .send({ parts: [{ partNumber: 1, etag: 'x' }] });
    expect(again.status).toBe(200);
    expect(again.body.job.id).toBe(jobId);
  });

  it('reuses an identical file in another space without uploading or processing it again', async () => {
    const first = await createSpace();
    const { file, sourceId } = await uploadedSource(first, 6 * MiB);
    const second = await createSpace();
    const res = await addSource(second, file);
    expect(res).toMatchObject({ reused: true, upload: null, source: { id: sourceId } });
    const { rows } = await owner.query(
      'SELECT count(*)::int AS n FROM processing_jobs WHERE source_id = $1',
      [sourceId],
    );
    expect(rows[0].n).toBe(1);
  });

  it('refuses non-PDF uploads and other users cannot see a source', async () => {
    const spaceId = await createSpace();
    await http
      .post(`/v1/spaces/${spaceId}/sources`)
      .send({
        filename: 'notes.docx',
        sizeBytes: 10,
        contentType: 'application/msword',
        sha256: 'a'.repeat(64),
      })
      .expect(415);
    await http.get('/v1/sources/01900000-0000-7000-8000-000000000000').expect(404);
    await http.get('/v1/blocks/999999999').expect(404);
  });

  it('the reconciler re-enqueues a stage whose enqueue was lost', async () => {
    const spaceId = await createSpace();
    const { jobId } = await uploadedSource(spaceId, 6 * MiB);
    await (await ioQueue.getJob(`${jobId}.probe.r1`))?.remove();
    const report = await reconciler.reconcileOnce();
    expect(report.enqueued).toBeGreaterThanOrEqual(1);
    expect(await ioQueue.getJob(`${jobId}.probe.r1`)).toBeTruthy();
  });

  it('removing a source from a space keeps the source', async () => {
    const spaceId = await createSpace();
    const { sourceId } = await uploadedSource(spaceId, 6 * MiB);
    await http.delete(`/v1/spaces/${spaceId}/sources/${sourceId}`).expect(204);
    await http.get(`/v1/sources/${sourceId}`).expect(200);
    const space = await http.get(`/v1/spaces/${spaceId}`).expect(200);
    expect(space.body.sources).toEqual([]);
  });
});
