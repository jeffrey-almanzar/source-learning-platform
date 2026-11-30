import { Controller, Get, Param, Query } from '@nestjs/common';
import { z } from 'zod';
import { type AuthUser, CurrentUser } from '../auth/auth.js';
import { CitationsService } from './citations.service.js';

const pagesQuery = z
  .object({ from: z.coerce.number().int().min(0), to: z.coerce.number().int().min(0) })
  .refine((q) => q.to >= q.from && q.to - q.from <= 50, 'pages: 0 <= from <= to, at most 51 pages');

@Controller('v1')
export class CitationsController {
  constructor(private readonly citations: CitationsService) {}

  /** Block → source, page index and label, highlight boxes, section path. */
  @Get('blocks/:blockId')
  resolve(
    @Param('blockId', { schema: z.coerce.number().int().positive() }) blockId: number,
    @CurrentUser() user: AuthUser,
  ) {
    return this.citations.resolve(blockId, user.userId);
  }

  @Get('sources/:sourceId/blocks')
  blocks(
    @Param('sourceId', { schema: z.uuid() }) sourceId: string,
    @Query({ schema: pagesQuery }) query: { from: number; to: number },
    @CurrentUser() user: AuthUser,
  ) {
    return this.citations.blocksOnPages(sourceId, user.userId, query.from, query.to);
  }

  @Get('sources/:sourceId/outline')
  outline(
    @Param('sourceId', { schema: z.uuid() }) sourceId: string,
    @CurrentUser() user: AuthUser,
  ) {
    return this.citations.outline(sourceId, user.userId);
  }
}
