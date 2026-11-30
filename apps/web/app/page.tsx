/**
 * Phase 1 placeholder: proves the web → API path works by showing the API's readiness report.
 * The real learning UI arrives in Phase 6 (docs/ROADMAP.md).
 */
export const dynamic = 'force-dynamic';

type Check = { status: 'up' | 'down'; critical: boolean; latencyMs: number; error?: string };
type Readiness = { status: string; checks: Record<string, Check> };

const API_URL = process.env.API_URL ?? `http://localhost:${process.env.API_PORT ?? 3010}`;

async function readiness(): Promise<Readiness | null> {
  try {
    const res = await fetch(`${API_URL}/health/ready`, { cache: 'no-store' });
    return (await res.json()) as Readiness;
  } catch {
    return null;
  }
}

export default async function Home() {
  const report = await readiness();
  return (
    <main id="main">
      <h1>Source Learning Platform</h1>
      <p>Master any topic from the sources you already own. Phase 1: foundation.</p>
      <h2>System status</h2>
      {report ? (
        <>
          <p>
            API readiness: <strong>{report.status}</strong>
          </p>
          <ul>
            {Object.entries(report.checks).map(([name, check]) => (
              <li key={name}>
                {name}: {check.status}
                {check.critical ? '' : ' (non-critical)'} · {check.latencyMs} ms
                {check.error ? ` · ${check.error}` : ''}
              </li>
            ))}
          </ul>
        </>
      ) : (
        <p>The API is not reachable at {API_URL}. Start it with `make up` or `make api`.</p>
      )}
    </main>
  );
}
