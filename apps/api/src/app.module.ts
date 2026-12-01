import { Module, StandardSchemaValidationPipe } from '@nestjs/common';
import { APP_FILTER, APP_GUARD, APP_PIPE } from '@nestjs/core';
import { ScheduleModule } from '@nestjs/schedule';
import { DevUserGuard } from './auth/auth.js';
import { CitationsModule } from './citations/citations.module.js';
import { LoggerModule } from 'nestjs-pino';
import { ProblemDetailsFilter } from './common/problem-details.filter.js';
import { ConfigModule, ENV } from './config/config.module.js';
import type { Env } from './config/env.js';
import { DbModule } from './db/db.module.js';
import { EventsModule } from './events/events.module.js';
import { HealthModule } from './health/health.module.js';
import { InfraModule } from './infra/infra.module.js';
import { ProcessingModule } from './processing/processing.module.js';
import { SourcesModule } from './sources/sources.module.js';
import { SpacesModule } from './spaces/spaces.module.js';

/**
 * Feature modules plug into the shared infrastructure (config, logging, DB, Redis, S3, health).
 * Phase 2: spaces, sources and uploads, processing jobs, progress events, citations. Curriculum,
 * learning, assistant and real auth arrive in the phases listed in docs/ROADMAP.md.
 */
@Module({
  imports: [
    ConfigModule,
    LoggerModule.forRootAsync({
      inject: [ENV],
      useFactory: (env: Env) => ({
        pinoHttp: {
          level: env.LOG_LEVEL,
          // Pretty logs when asked (native dev); structured JSON otherwise (Loki / CloudWatch).
          ...(env.LOG_PRETTY
            ? { transport: { target: 'pino-pretty', options: { singleLine: true } } }
            : {}),
          redact: ['req.headers.authorization', 'req.headers.cookie', 'res.headers["set-cookie"]'],
          autoLogging: { ignore: (req) => req.url?.startsWith('/health') ?? false },
        },
      }),
    }),
    DbModule,
    InfraModule,
    ScheduleModule.forRoot(),
    HealthModule,
    ProcessingModule,
    SourcesModule,
    SpacesModule,
    EventsModule,
    CitationsModule,
  ],
  providers: [
    { provide: APP_FILTER, useClass: ProblemDetailsFilter },
    // Validates every @Body/@Query/@Param that declares a `schema` (Zod, via Standard Schema).
    { provide: APP_PIPE, useValue: new StandardSchemaValidationPipe() },
    // Auth seam until Phase 6 (ADR-026): acts as the seeded dev user; fails closed in production.
    { provide: APP_GUARD, useClass: DevUserGuard },
  ],
})
export class AppModule {}
