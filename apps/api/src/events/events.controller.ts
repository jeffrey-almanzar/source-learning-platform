import { Controller, type MessageEvent, Param, Sse } from '@nestjs/common';
import { concat, defer, from, interval, map, merge, mergeMap, type Observable } from 'rxjs';
import { z } from 'zod';
import { type AuthUser, CurrentUser } from '../auth/auth.js';
import { SourcesService } from '../sources/sources.service.js';
import { SpacesService } from '../spaces/spaces.service.js';
import { EventsService, sourceChannel, spaceChannel } from './events.service.js';

const HEARTBEAT_MS = 15_000;
const uuidParam = { schema: z.uuid() };

/**
 * Server-Sent Events: an initial `snapshot` with the authoritative status, then live `progress`
 * events, plus `heartbeat`s that keep proxies from closing idle connections. The ownership check
 * happens in the snapshot, before any live event is sent.
 */
@Controller('v1')
export class EventsController {
  constructor(
    private readonly events: EventsService,
    private readonly sources: SourcesService,
    private readonly spaces: SpacesService,
  ) {}

  @Sse('sources/:sourceId/events')
  sourceEvents(
    @Param('sourceId', uuidParam) sourceId: string,
    @CurrentUser() user: AuthUser,
  ): Observable<MessageEvent> {
    const snapshot = defer(() => from(this.sources.status(sourceId, user.userId))).pipe(
      map((data): MessageEvent => ({ type: 'snapshot', data })),
    );
    return concat(snapshot, this.live([sourceChannel(sourceId)]));
  }

  /** Progress for the space itself and for every source in it (per-book progress, ARCHITECTURE §6.5). */
  @Sse('spaces/:spaceId/events')
  spaceEvents(
    @Param('spaceId', uuidParam) spaceId: string,
    @CurrentUser() user: AuthUser,
  ): Observable<MessageEvent> {
    return defer(() => from(this.spaces.get(spaceId, user.userId))).pipe(
      mergeMap((space) =>
        concat(
          from([{ type: 'snapshot', data: space } as MessageEvent]),
          this.live([spaceChannel(spaceId), ...space.sources.map((s) => sourceChannel(s.id))]),
        ),
      ),
    );
  }

  private live(channels: string[]): Observable<MessageEvent> {
    return merge(
      ...channels.map((c) =>
        this.events.stream(c).pipe(map((data): MessageEvent => ({ type: 'progress', data }))),
      ),
      interval(HEARTBEAT_MS).pipe(map((): MessageEvent => ({ type: 'heartbeat', data: {} }))),
    );
  }
}
