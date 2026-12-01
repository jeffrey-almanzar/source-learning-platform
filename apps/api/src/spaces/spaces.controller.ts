import { Body, Controller, Delete, Get, HttpCode, Param, Post, Put, Query } from '@nestjs/common';
import { z } from 'zod';
import { type AuthUser, CurrentUser } from '../auth/auth.js';
import { createSourceSchema, type CreateSourceBody } from '../sources/sources.schemas.js';
import { SourcesService } from '../sources/sources.service.js';
import {
  createSpaceSchema,
  listQuerySchema,
  profileSchema,
  type CreateSpaceBody,
  type ListQuery,
  type ProfileBody,
} from './spaces.schemas.js';
import { SpacesService } from './spaces.service.js';

const uuidParam = { schema: z.uuid() };

@Controller('v1/spaces')
export class SpacesController {
  constructor(
    private readonly spaces: SpacesService,
    private readonly sources: SourcesService,
  ) {}

  @Post()
  create(
    @Body({ schema: createSpaceSchema }) body: CreateSpaceBody,
    @CurrentUser() user: AuthUser,
  ) {
    return this.spaces.create(user.userId, body);
  }

  @Get()
  list(@Query({ schema: listQuerySchema }) query: ListQuery, @CurrentUser() user: AuthUser) {
    return this.spaces.list(user.userId, query);
  }

  @Get(':spaceId')
  get(@Param('spaceId', uuidParam) spaceId: string, @CurrentUser() user: AuthUser) {
    return this.spaces.get(spaceId, user.userId);
  }

  @Delete(':spaceId')
  @HttpCode(204)
  async remove(@Param('spaceId', uuidParam) spaceId: string, @CurrentUser() user: AuthUser) {
    await this.spaces.remove(spaceId, user.userId);
  }

  /** Goal, prior knowledge, depth, time; each change creates a new version. */
  @Put(':spaceId/profile')
  setProfile(
    @Param('spaceId', uuidParam) spaceId: string,
    @Body({ schema: profileSchema }) body: ProfileBody,
    @CurrentUser() user: AuthUser,
  ) {
    return this.spaces.setProfile(spaceId, user.userId, body);
  }

  /**
   * Adds a PDF to the space: reuses an identical file the user already uploaded (no upload, no
   * reprocessing), otherwise starts a multipart upload. 201 either way; `reused` says which.
   */
  @Post(':spaceId/sources')
  async addSource(
    @Param('spaceId', uuidParam) spaceId: string,
    @Body({ schema: createSourceSchema }) body: CreateSourceBody,
    @CurrentUser() user: AuthUser,
  ) {
    await this.spaces.ownedSpace(spaceId, user.userId);
    return this.sources.addToSpace(spaceId, user.userId, body);
  }

  @Delete(':spaceId/sources/:sourceId')
  @HttpCode(204)
  async removeSource(
    @Param('spaceId', uuidParam) spaceId: string,
    @Param('sourceId', uuidParam) sourceId: string,
    @CurrentUser() user: AuthUser,
  ) {
    await this.spaces.removeSource(spaceId, sourceId, user.userId);
  }
}
