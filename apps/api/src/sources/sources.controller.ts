import {
  BadRequestException,
  Body,
  Controller,
  Delete,
  Get,
  Headers,
  HttpCode,
  Param,
  Post,
  Res,
} from '@nestjs/common';
import type { Response } from 'express';
import { z } from 'zod';
import { type AuthUser, CurrentUser } from '../auth/auth.js';
import {
  completeUploadSchema,
  idempotencyKeySchema,
  signPartsSchema,
  type CompleteUploadBody,
  type SignPartsBody,
} from './sources.schemas.js';
import { SourcesService } from './sources.service.js';

const sourceIdParam = { schema: z.uuid() };

/** Sources are created through a space (POST /v1/spaces/:id/sources); these routes act on one. */
@Controller('v1/sources')
export class SourcesController {
  constructor(private readonly sources: SourcesService) {}

  @Get(':sourceId')
  get(@Param('sourceId', sourceIdParam) sourceId: string, @CurrentUser() user: AuthUser) {
    return this.sources.get(sourceId, user.userId);
  }

  /** Authoritative processing status from Postgres (the SSE stream is best-effort). */
  @Get(':sourceId/status')
  status(@Param('sourceId', sourceIdParam) sourceId: string, @CurrentUser() user: AuthUser) {
    return this.sources.status(sourceId, user.userId);
  }

  /** Presigned URLs for the next batch of parts (max 100 per call). */
  @Post(':sourceId/upload/parts')
  @HttpCode(200)
  signParts(
    @Param('sourceId', sourceIdParam) sourceId: string,
    @Body({ schema: signPartsSchema }) body: SignPartsBody,
    @CurrentUser() user: AuthUser,
  ) {
    return this.sources.signParts(sourceId, user.userId, body.partNumbers);
  }

  /** Completes the upload and starts processing. 202 when a job was created, 200 on a repeat. */
  @Post(':sourceId/upload/complete')
  async complete(
    @Param('sourceId', sourceIdParam) sourceId: string,
    @Body({ schema: completeUploadSchema }) body: CompleteUploadBody,
    @CurrentUser() user: AuthUser,
    @Res({ passthrough: true }) res: Response,
  ) {
    const { source, job, created } = await this.sources.completeUpload(sourceId, user.userId, body);
    res.status(created ? 202 : 200);
    return { source, job };
  }

  @Delete(':sourceId/upload')
  abort(@Param('sourceId', sourceIdParam) sourceId: string, @CurrentUser() user: AuthUser) {
    return this.sources.abortUpload(sourceId, user.userId);
  }

  /** A short-lived URL for the PDF viewer (ADR-028). */
  @Get(':sourceId/file')
  file(@Param('sourceId', sourceIdParam) sourceId: string, @CurrentUser() user: AuthUser) {
    return this.sources.viewerUrl(sourceId, user.userId);
  }

  /** Reprocess the source. Requires an Idempotency-Key header so request retries are safe. */
  @Post(':sourceId/jobs')
  @HttpCode(202)
  reprocess(
    @Param('sourceId', sourceIdParam) sourceId: string,
    @Headers('idempotency-key') idempotencyKey: string | undefined,
    @CurrentUser() user: AuthUser,
  ) {
    const key = idempotencyKeySchema.safeParse(idempotencyKey);
    if (!key.success)
      throw new BadRequestException(key.error.issues[0]?.message ?? 'invalid Idempotency-Key');
    return this.sources.reprocess(sourceId, user.userId, key.data);
  }
}
