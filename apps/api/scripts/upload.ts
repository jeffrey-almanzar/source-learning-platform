/**
 * Upload test client (Phase 2, until the web UI exists). Mirrors what the browser will do:
 * hash the file -> add it to a space (reused if already uploaded) -> sign parts -> PUT parts
 * straight to storage in parallel with retries -> complete -> follow progress over SSE.
 *
 * Usage: node scripts/upload.ts <file.pdf> [--space SPACE_ID | --space-title TITLE] [--title TITLE]
 *                                [--api http://localhost:3010] [--no-follow]
 * Until real auth (Phase 6), the API acts as the seeded dev user (ADR-026).
 */
import { createHash } from 'node:crypto';
import { createReadStream, existsSync } from 'node:fs';
import { open, stat } from 'node:fs/promises';
import path from 'node:path';

const args = process.argv.slice(2);
const opt = (name: string) => (args.includes(name) ? args[args.indexOf(name) + 1] : undefined);
const valued = new Set(['--space', '--space-title', '--title', '--api']);
const file = args.find((a, i) => !a.startsWith('--') && !valued.has(args[i - 1] ?? ''));
if (!file) {
  console.error(
    'usage: node scripts/upload.ts <file.pdf> [--space ID | --space-title TITLE] [--title TITLE] [--api URL] [--no-follow]',
  );
  process.exit(2);
}
const envFile = path.resolve(import.meta.dirname, '../../../.env');
if (existsSync(envFile)) process.loadEnvFile(envFile);
const api = opt('--api') ?? `http://localhost:${process.env.API_PORT ?? 3010}`;
const follow = !args.includes('--no-follow');
const CONCURRENCY = 4;

async function call<T>(method: string, route: string, body?: unknown): Promise<T> {
  const res = await fetch(`${api}${route}`, {
    method,
    headers: body ? { 'content-type': 'application/json' } : {},
    body: body ? JSON.stringify(body) : undefined,
  });
  const text = await res.text();
  if (!res.ok) throw new Error(`${method} ${route} -> ${res.status}: ${text}`);
  return (text ? JSON.parse(text) : undefined) as T;
}

async function sha256(p: string): Promise<string> {
  const hash = createHash('sha256');
  for await (const chunk of createReadStream(p)) hash.update(chunk as Buffer);
  return hash.digest('hex');
}

const { size } = await stat(file);
let spaceId = opt('--space');
if (!spaceId) {
  const space = await call<{ id: string }>('POST', '/v1/spaces', {
    title: opt('--space-title') ?? 'Uploads',
  });
  spaceId = space.id;
  console.log(`space ${spaceId}`);
}

const added = await call<{
  source: { id: string; status: string };
  upload: { partSizeBytes: number; totalParts: number } | null;
  reused: boolean;
}>('POST', `/v1/spaces/${spaceId}/sources`, {
  filename: path.basename(file),
  sizeBytes: size,
  contentType: 'application/pdf',
  sha256: await sha256(file),
  ...(opt('--title') ? { title: opt('--title') } : {}),
});
const sourceId = added.source.id;

if (added.reused && !added.upload) {
  console.log(
    `source ${sourceId}: already uploaded (status ${added.source.status}); attached to the space, nothing to upload`,
  );
} else {
  const { partSizeBytes, totalParts } = added.upload!;
  console.log(`source ${sourceId}: ${(size / 1024 ** 2).toFixed(1)} MiB in ${totalParts} part(s)`);
  const handle = await open(file, 'r');
  const etags = new Map<number, string>();
  const started = Date.now();
  let uploaded = 0;

  async function putPart(partNumber: number, url: string): Promise<void> {
    const offset = (partNumber - 1) * partSizeBytes;
    const length = Math.min(partSizeBytes, size - offset);
    const buffer = Buffer.alloc(length);
    await handle.read(buffer, 0, length, offset);
    for (let attempt = 1; ; attempt++) {
      try {
        const res = await fetch(url, { method: 'PUT', body: buffer });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        etags.set(partNumber, res.headers.get('etag') ?? '');
        uploaded += length;
        process.stdout.write(`\r  uploaded ${((uploaded / size) * 100).toFixed(1)}%   `);
        return;
      } catch (error) {
        if (attempt >= 4) throw new Error(`part ${partNumber}: ${(error as Error).message}`);
        await new Promise((r) => setTimeout(r, 500 * 2 ** attempt));
      }
    }
  }

  try {
    const all = Array.from({ length: totalParts }, (_, i) => i + 1);
    for (let i = 0; i < all.length; i += 100) {
      const { parts } = await call<{ parts: { partNumber: number; url: string }[] }>(
        'POST',
        `/v1/sources/${sourceId}/upload/parts`,
        { partNumbers: all.slice(i, i + 100) },
      );
      const queue = [...parts];
      await Promise.all(
        Array.from({ length: CONCURRENCY }, async () => {
          for (let p = queue.shift(); p; p = queue.shift()) await putPart(p.partNumber, p.url);
        }),
      );
    }
  } catch (error) {
    console.error(`\nupload failed, aborting: ${(error as Error).message}`);
    await call('DELETE', `/v1/sources/${sourceId}/upload`).catch(() => {});
    process.exit(1);
  } finally {
    await handle.close();
  }
  console.log(`\n  uploaded in ${((Date.now() - started) / 1000).toFixed(1)}s`);
  const completed = await call<{ job: { id: string } }>(
    'POST',
    `/v1/sources/${sourceId}/upload/complete`,
    {
      parts: [...etags].map(([partNumber, etag]) => ({ partNumber, etag })),
    },
  );
  console.log(`  job ${completed.job.id} created`);
}

if (!follow) process.exit(0);

// Follow progress over SSE (ADR-018) until the source is ready or its job fails.
const res = await fetch(`${api}/v1/sources/${sourceId}/events`, {
  headers: { accept: 'text/event-stream' },
});
if (!res.ok || !res.body) throw new Error(`events: HTTP ${res.status}`);
const decoder = new TextDecoder();
let buffer = '';
const started = Date.now();
for await (const chunk of res.body as unknown as AsyncIterable<Uint8Array>) {
  buffer += decoder.decode(chunk, { stream: true });
  for (let i = buffer.indexOf('\n\n'); i !== -1; i = buffer.indexOf('\n\n')) {
    const raw = buffer.slice(0, i);
    buffer = buffer.slice(i + 2);
    const type = /^event: (.*)$/m.exec(raw)?.[1];
    const data = /^data: (.*)$/m.exec(raw)?.[1];
    if (!data || type === 'heartbeat') continue;
    const event = JSON.parse(data);
    const elapsed = `${((Date.now() - started) / 1000).toFixed(0)}s`.padStart(6);
    if (type === 'snapshot') {
      console.log(
        `${elapsed}  status ${event.source.status}${event.job ? `, job ${event.job.status}` : ''}`,
      );
      if (event.source.status === 'ready' && event.job?.status === 'succeeded') process.exit(0);
      continue;
    }
    const detail =
      event.progress !== undefined
        ? ` ${event.progress}%`
        : event.errorCode
          ? ` ${event.errorCode}: ${event.message}`
          : '';
    if (event.type !== 'stage.progress' || event.progress % 10 === 0)
      console.log(`${elapsed}  ${event.type} ${event.stage ?? ''}${detail}`);
    if (event.type === 'job.succeeded') process.exit(0);
    if (event.type === 'job.failed' || event.type === 'job.cancelled') process.exit(1);
  }
}
