import { ConflictException, Inject, Injectable, NotFoundException } from '@nestjs/common';
import { and, asc, desc, eq, isNull, lt, max } from 'drizzle-orm';
import { v7 as uuidv7 } from 'uuid';
import { DB, type Database } from '../db/db.module.js';
import { learnerProfiles, sources, spaceSources, spaces } from '../db/schema/index.js';
import type { Tx } from '../processing/processing.service.js';
import { type SourceView, toSourceView } from '../sources/sources.service.js';
import type { CreateSpaceBody, ListQuery, ProfileBody } from './spaces.schemas.js';

type SpaceRow = typeof spaces.$inferSelect;
type ProfileRow = typeof learnerProfiles.$inferSelect;

export type ProfileView = Omit<ProfileRow, 'spaceId'>;
export type SpaceView = {
  id: string;
  title: string;
  status: SpaceRow['status'];
  createdAt: Date;
  updatedAt: Date;
};
export type SpaceDetail = SpaceView & { profile: ProfileView | null; sources: SourceView[] };

const toView = (s: SpaceRow): SpaceView => ({
  id: s.id,
  title: s.title,
  status: s.status,
  createdAt: s.createdAt,
  updatedAt: s.updatedAt,
});

/** Spaces: a topic, its learner profile (versioned) and the sources it uses. */
@Injectable()
export class SpacesService {
  constructor(@Inject(DB) private readonly db: Database) {}

  async create(ownerId: string, body: CreateSpaceBody): Promise<SpaceDetail> {
    const id = uuidv7();
    await this.db.transaction(async (tx) => {
      await tx.insert(spaces).values({ id, ownerId, title: body.title });
      if (body.profile) await this.insertProfile(tx, id, body.profile);
    });
    return this.get(id, ownerId);
  }

  async list(
    ownerId: string,
    query: ListQuery,
  ): Promise<{ items: SpaceView[]; nextCursor: string | null }> {
    const rows = await this.db
      .select()
      .from(spaces)
      .where(
        and(
          eq(spaces.ownerId, ownerId),
          isNull(spaces.deletedAt),
          // UUIDv7 ids are time-ordered, so the id doubles as a stable keyset cursor.
          query.cursor ? lt(spaces.id, query.cursor) : undefined,
        ),
      )
      .orderBy(desc(spaces.id))
      .limit(query.limit + 1);
    const page = rows.slice(0, query.limit);
    return {
      items: page.map(toView),
      nextCursor: rows.length > query.limit ? page[page.length - 1]!.id : null,
    };
  }

  async get(spaceId: string, ownerId: string): Promise<SpaceDetail> {
    const space = await this.ownedSpace(spaceId, ownerId);
    const [profile] = await this.db
      .select()
      .from(learnerProfiles)
      .where(eq(learnerProfiles.spaceId, spaceId))
      .orderBy(desc(learnerProfiles.version))
      .limit(1);
    const rows = await this.db
      .select({ source: sources })
      .from(spaceSources)
      .innerJoin(sources, eq(sources.id, spaceSources.sourceId))
      .where(and(eq(spaceSources.spaceId, spaceId), isNull(sources.deletedAt)))
      .orderBy(asc(spaceSources.addedAt));
    return {
      ...toView(space),
      profile: profile ? this.profileView(profile) : null,
      sources: rows.map((r) => toSourceView(r.source)),
    };
  }

  /** Profiles are immutable versions; changing one inserts the next version (CURRICULUM_DESIGN §5). */
  async setProfile(spaceId: string, ownerId: string, body: ProfileBody): Promise<ProfileView> {
    await this.ownedSpace(spaceId, ownerId);
    const row = await this.db.transaction((tx) => this.insertProfile(tx, spaceId, body));
    return this.profileView(row);
  }

  /** Removes a source from the space (the source itself stays: other spaces may use it). */
  async removeSource(spaceId: string, sourceId: string, ownerId: string): Promise<void> {
    await this.ownedSpace(spaceId, ownerId);
    const removed = await this.db
      .delete(spaceSources)
      .where(and(eq(spaceSources.spaceId, spaceId), eq(spaceSources.sourceId, sourceId)))
      .returning();
    if (removed.length === 0) throw new NotFoundException('source is not in this space');
    // A curriculum built on the removed source is out of date (ARCHITECTURE §6.4).
    await this.db
      .update(spaces)
      .set({ status: 'stale', updatedAt: new Date() })
      .where(and(eq(spaces.id, spaceId), eq(spaces.status, 'ready')));
  }

  async remove(spaceId: string, ownerId: string): Promise<void> {
    await this.ownedSpace(spaceId, ownerId);
    await this.db
      .update(spaces)
      .set({ deletedAt: new Date(), updatedAt: new Date() })
      .where(eq(spaces.id, spaceId));
  }

  async ownedSpace(spaceId: string, ownerId: string): Promise<SpaceRow> {
    const [space] = await this.db
      .select()
      .from(spaces)
      .where(and(eq(spaces.id, spaceId), eq(spaces.ownerId, ownerId), isNull(spaces.deletedAt)));
    if (!space) throw new NotFoundException('space not found');
    return space;
  }

  private async insertProfile(tx: Tx, spaceId: string, body: ProfileBody): Promise<ProfileRow> {
    // Lock the space row so concurrent profile updates get distinct version numbers.
    await tx.select({ id: spaces.id }).from(spaces).where(eq(spaces.id, spaceId)).for('update');
    const [{ current } = { current: 0 }] = await tx
      .select({ current: max(learnerProfiles.version) })
      .from(learnerProfiles)
      .where(eq(learnerProfiles.spaceId, spaceId));
    const [row] = await tx
      .insert(learnerProfiles)
      .values({
        id: uuidv7(),
        spaceId,
        version: (current ?? 0) + 1,
        goal: body.goal,
        priorKnowledge: body.priorKnowledge ?? null,
        depth: body.depth,
        minutesPerWeek: body.minutesPerWeek ?? null,
      })
      .returning();
    if (!row) throw new ConflictException('could not save the profile');
    return row;
  }

  private profileView({ spaceId: _spaceId, ...rest }: ProfileRow): ProfileView {
    return rest;
  }
}
