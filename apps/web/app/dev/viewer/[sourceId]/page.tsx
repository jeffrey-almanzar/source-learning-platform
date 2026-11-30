import { CitationViewer } from '../../../../components/CitationViewer';

/**
 * Phase 2 test page (ROADMAP Phase 2): opens a source's PDF at a page and draws the boxes of the
 * blocks stored for it. `?block=ID` opens the page of that block and highlights it, exactly as a
 * citation will in the lesson reader (ADR-028). The real reader arrives in Phase 6.
 */
export default async function ViewerPage({
  params,
  searchParams,
}: {
  params: Promise<{ sourceId: string }>;
  searchParams: Promise<{ [key: string]: string | string[] | undefined }>;
}) {
  const { sourceId } = await params;
  const query = await searchParams;
  const page = Number(typeof query.page === 'string' ? query.page : 0) || 0;
  const block = typeof query.block === 'string' ? Number(query.block) : null;
  return (
    <main id="main" style={{ maxWidth: 'none' }}>
      <h1>Citation viewer (test page)</h1>
      <CitationViewer sourceId={sourceId} initialPage={page} highlightBlock={block} />
    </main>
  );
}
