'use client';

import { useEffect, useRef, useState } from 'react';
import type { PDFDocumentProxy } from 'pdfjs-dist';

type BBox = { page: number; x0: number; y0: number; x1: number; y1: number };
type Citation = {
  blockId: number;
  kind: string;
  text: string;
  pageStart: number;
  pageEnd: number;
  pageLabel: string | null;
  bboxes: BBox[];
  sectionPath: string[];
  ocr: boolean;
};

const SCALE = 1.4;

async function json<T>(url: string): Promise<T> {
  const res = await fetch(url);
  if (!res.ok) throw new Error(`${url}: HTTP ${res.status}`);
  return (await res.json()) as T;
}

/** Renders one PDF page with pdf.js and overlays the stored block boxes (PDF points, top-left). */
export function CitationViewer(props: {
  sourceId: string;
  initialPage: number;
  highlightBlock: number | null;
}) {
  const { sourceId, highlightBlock } = props;
  const canvas = useRef<HTMLCanvasElement>(null);
  const [pdf, setPdf] = useState<PDFDocumentProxy | null>(null);
  const [page, setPage] = useState(props.initialPage);
  const [size, setSize] = useState<{ w: number; h: number } | null>(null);
  const [blocks, setBlocks] = useState<Citation[]>([]);
  const [selected, setSelected] = useState<Citation | null>(null);
  const [error, setError] = useState<string | null>(null);

  // A citation link opens the page its block starts on.
  useEffect(() => {
    if (highlightBlock === null) return;
    json<Citation>(`/api/v1/blocks/${highlightBlock}`)
      .then((c) => {
        setSelected(c);
        setPage(c.pageStart);
      })
      .catch((e: Error) => setError(e.message));
  }, [highlightBlock]);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      const pdfjs = await import('pdfjs-dist');
      pdfjs.GlobalWorkerOptions.workerSrc = new URL(
        'pdfjs-dist/build/pdf.worker.min.mjs',
        import.meta.url,
      ).toString();
      // A short-lived presigned URL for this one object (ADR-028).
      const { url } = await json<{ url: string }>(`/api/v1/sources/${sourceId}/file`);
      const doc = await pdfjs.getDocument({ url }).promise;
      if (!cancelled) setPdf(doc);
    })().catch((e: Error) => setError(e.message));
    return () => {
      cancelled = true;
    };
  }, [sourceId]);

  useEffect(() => {
    if (!pdf || !canvas.current) return;
    let cancelled = false;
    (async () => {
      const p = await pdf.getPage(page + 1);
      const viewport = p.getViewport({ scale: SCALE });
      const c = canvas.current!;
      c.width = viewport.width;
      c.height = viewport.height;
      await p.render({ canvas: c, viewport }).promise;
      if (!cancelled) setSize({ w: viewport.width, h: viewport.height });
      const onPage = await json<Citation[]>(
        `/api/v1/sources/${sourceId}/blocks?from=${page}&to=${page}`,
      );
      if (!cancelled) setBlocks(onPage);
    })().catch((e: Error) => setError(e.message));
    return () => {
      cancelled = true;
    };
  }, [pdf, page, sourceId]);

  const boxes = blocks.flatMap((b) =>
    b.bboxes.filter((x) => x.page === page).map((x) => ({ b, x })),
  );
  return (
    <div>
      <p>
        <button onClick={() => setPage((p) => Math.max(0, p - 1))} disabled={page === 0}>
          Previous
        </button>{' '}
        Page {page + 1}
        {pdf ? ` of ${pdf.numPages}` : ''}{' '}
        <button onClick={() => setPage((p) => (pdf ? Math.min(pdf.numPages - 1, p + 1) : p))}>
          Next
        </button>{' '}
        · {blocks.length} blocks
      </p>
      {error && <p role="alert">{error}</p>}
      <div style={{ display: 'flex', gap: '1rem', alignItems: 'flex-start' }}>
        <div style={{ position: 'relative', width: size?.w, height: size?.h, flex: 'none' }}>
          <canvas ref={canvas} />
          {boxes.map(({ b, x }, i) => {
            const active = selected?.blockId === b.blockId;
            return (
              <button
                key={`${b.blockId}-${i}`}
                title={`#${b.blockId} ${b.kind}`}
                aria-label={`Block ${b.blockId}, ${b.kind}`}
                onClick={() => setSelected(b)}
                style={{
                  position: 'absolute',
                  left: x.x0 * SCALE,
                  top: x.y0 * SCALE,
                  width: (x.x1 - x.x0) * SCALE,
                  height: (x.y1 - x.y0) * SCALE,
                  border: active ? '2px solid #d33' : '1px solid rgba(40, 90, 220, 0.5)',
                  background: active ? 'rgba(255, 220, 0, 0.35)' : 'rgba(40, 90, 220, 0.06)',
                  padding: 0,
                  cursor: 'pointer',
                }}
              />
            );
          })}
        </div>
        <aside style={{ maxWidth: '28rem' }}>
          {selected ? (
            <>
              <h2>
                Block #{selected.blockId} · {selected.kind}
              </h2>
              <p>
                {selected.sectionPath.join(' › ')} · p.{' '}
                {selected.pageLabel ?? selected.pageStart + 1}
                {selected.pageEnd > selected.pageStart ? ` (continues on the next page)` : ''}
                {selected.ocr ? ' · OCR' : ''}
              </p>
              <p>{selected.text}</p>
            </>
          ) : (
            <p>Click a box to see the block stored for it.</p>
          )}
        </aside>
      </div>
    </div>
  );
}
