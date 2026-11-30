import { Inject, Injectable, NotFoundException } from '@nestjs/common';
import { and, asc, eq, gte, isNull, lte } from 'drizzle-orm';
import { DB, type Database } from '../db/db.module.js';
import { sourceBlocks, sourceSections, sources } from '../db/schema/index.js';

export type BBox = { page: number; x0: number; y0: number; x1: number; y1: number };

/** Everything the PDF viewer needs to open a citation (ADR-012, ADR-028). */
export type CitationView = {
  blockId: number;
  sourceId: string;
  sourceTitle: string;
  kind: (typeof sourceBlocks.$inferSelect)['kind'];
  text: string;
  /** 0-based page positions in the PDF (what the viewer opens). */
  pageStart: number;
  pageEnd: number;
  /** Printed page number of pageStart, as readers expect it ("p. 71"). */
  pageLabel: string | null;
  bboxes: BBox[];
  sectionPath: string[];
  ocr: boolean;
  /** False when the block belongs to an older processing of the source. */
  current: boolean;
};

@Injectable()
export class CitationsService {
  constructor(@Inject(DB) private readonly db: Database) {}

  /** Resolves a block to its page and regions; only for blocks of the user's own sources. */
  async resolve(blockId: number, ownerId: string): Promise<CitationView> {
    const [row] = await this.db
      .select({ block: sourceBlocks, source: sources, sectionPath: sourceSections.path })
      .from(sourceBlocks)
      .innerJoin(sources, eq(sources.id, sourceBlocks.sourceId))
      .innerJoin(sourceSections, eq(sourceSections.id, sourceBlocks.sectionId))
      .where(
        and(eq(sourceBlocks.id, blockId), eq(sources.ownerId, ownerId), isNull(sources.deletedAt)),
      );
    if (!row) throw new NotFoundException('block not found');
    return this.view(row.block, row.source, row.sectionPath);
  }

  /** Blocks on a page range of a source's current version (viewer overlays, debugging). */
  async blocksOnPages(
    sourceId: string,
    ownerId: string,
    from: number,
    to: number,
  ): Promise<CitationView[]> {
    const [source] = await this.db
      .select()
      .from(sources)
      .where(
        and(eq(sources.id, sourceId), eq(sources.ownerId, ownerId), isNull(sources.deletedAt)),
      );
    if (!source) throw new NotFoundException('source not found');
    if (!source.activeJobId) return [];
    const rows = await this.db
      .select({ block: sourceBlocks, sectionPath: sourceSections.path })
      .from(sourceBlocks)
      .innerJoin(sourceSections, eq(sourceSections.id, sourceBlocks.sectionId))
      .where(
        and(
          eq(sourceBlocks.jobId, source.activeJobId),
          lte(sourceBlocks.pageStart, to),
          gte(sourceBlocks.pageEnd, from),
        ),
      )
      .orderBy(asc(sourceBlocks.ordinal))
      .limit(2000);
    return rows.map((r) => this.view(r.block, source, r.sectionPath));
  }

  /** The source's section tree (current version), flattened in reading order. */
  async outline(sourceId: string, ownerId: string) {
    const [source] = await this.db
      .select()
      .from(sources)
      .where(
        and(eq(sources.id, sourceId), eq(sources.ownerId, ownerId), isNull(sources.deletedAt)),
      );
    if (!source) throw new NotFoundException('source not found');
    if (!source.activeJobId) return { items: [] };
    const items = await this.db
      .select({
        id: sourceSections.id,
        parentId: sourceSections.parentId,
        level: sourceSections.level,
        title: sourceSections.title,
        role: sourceSections.role,
        pageStart: sourceSections.pageStart,
        pageEnd: sourceSections.pageEnd,
      })
      .from(sourceSections)
      .where(eq(sourceSections.jobId, source.activeJobId))
      .orderBy(asc(sourceSections.ordinal));
    return { items };
  }

  private view(
    block: typeof sourceBlocks.$inferSelect,
    source: typeof sources.$inferSelect,
    sectionPath: string[],
  ): CitationView {
    return {
      blockId: block.id,
      sourceId: source.id,
      sourceTitle: source.title,
      kind: block.kind,
      text: block.text,
      pageStart: block.pageStart,
      pageEnd: block.pageEnd,
      pageLabel: block.pageLabel,
      bboxes: block.bboxes as BBox[],
      sectionPath,
      ocr: block.ocr,
      current: block.jobId === source.activeJobId,
    };
  }
}
