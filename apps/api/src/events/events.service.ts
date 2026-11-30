import {
  Inject,
  Injectable,
  Logger,
  type OnApplicationShutdown,
  type OnModuleInit,
} from '@nestjs/common';
import { Redis } from 'ioredis';
import { Observable, Subject } from 'rxjs';
import { ENV } from '../config/config.module.js';
import type { Env } from '../config/env.js';
import type { ProgressEvent } from '../contracts/generated/progress-event.js';

/** Channels published by Python workers (ARCHITECTURE §6.5). */
const PATTERNS = ['source:*:events', 'space:*:events'];

/**
 * Fans Redis pub/sub progress events out to SSE subscribers. One pattern subscription per API
 * instance, regardless of how many browsers are connected. Delivery is best-effort by design:
 * clients fall back to GET …/status (Postgres is the truth).
 */
@Injectable()
export class EventsService implements OnModuleInit, OnApplicationShutdown {
  private readonly logger = new Logger(EventsService.name);
  private readonly subscriber: Redis;
  private readonly streams = new Map<
    string,
    { subject: Subject<ProgressEvent>; listeners: number }
  >();

  constructor(@Inject(ENV) env: Env) {
    // A subscribed connection can't run other commands, so it gets its own client.
    this.subscriber = new Redis(env.REDIS_URL, {
      connectionName: 'lp-api-events',
      lazyConnect: true,
    });
  }

  async onModuleInit(): Promise<void> {
    this.subscriber.on('pmessage', (_pattern, channel, message) => this.dispatch(channel, message));
    this.subscriber.on('error', (err) => this.logger.warn({ err }, 'events subscriber error'));
    await this.subscriber.connect();
    await this.subscriber.psubscribe(...PATTERNS);
  }

  async onApplicationShutdown(): Promise<void> {
    for (const { subject } of this.streams.values()) subject.complete();
    await this.subscriber.quit().catch(() => this.subscriber.disconnect());
  }

  /** Live events for one channel. The last listener leaving releases the stream. */
  stream(channel: string): Observable<ProgressEvent> {
    return new Observable<ProgressEvent>((observer) => {
      let entry = this.streams.get(channel);
      if (!entry) {
        entry = { subject: new Subject<ProgressEvent>(), listeners: 0 };
        this.streams.set(channel, entry);
      }
      entry.listeners++;
      const sub = entry.subject.subscribe(observer);
      return () => {
        sub.unsubscribe();
        const current = this.streams.get(channel);
        if (current && --current.listeners === 0) this.streams.delete(channel);
      };
    });
  }

  private dispatch(channel: string, message: string): void {
    const entry = this.streams.get(channel);
    if (!entry) return;
    try {
      entry.subject.next(JSON.parse(message) as ProgressEvent);
    } catch {
      this.logger.warn({ channel }, 'dropped malformed progress event');
    }
  }
}

export const sourceChannel = (sourceId: string) => `source:${sourceId}:events`;
export const spaceChannel = (spaceId: string) => `space:${spaceId}:events`;
