import { PIPELINES, type PipelineStage } from '../../contracts/generated/pipeline.js';
import type { JobType, StageJobPayload, StageName } from '../../contracts/generated/stage-job.js';

export type { JobType, PipelineStage, StageJobPayload, StageName };
export { PIPELINES };

/**
 * Deterministic BullMQ job id for one stage run (ADR-005). Re-adding the same id is a no-op,
 * which makes every enqueue (API, worker, reconciler) idempotent. BullMQ forbids ':' in ids.
 */
export function bullJobId(processingJobId: string, stage: StageName, run: number): string {
  return `${processingJobId}.${stage}.r${run}`;
}

export function stagesFor(jobType: JobType): readonly PipelineStage[] {
  return PIPELINES[jobType];
}

export function stageDefinition(jobType: JobType, stage: StageName): PipelineStage {
  const def = PIPELINES[jobType].find((s) => s.name === stage);
  if (!def) throw new Error(`stage "${stage}" is not part of the ${jobType} pipeline`);
  return def;
}

/** What a job is about: exactly one subject per job type (mirrors the DB check constraint). */
export type JobSubject =
  | { jobType: 'source'; sourceId: string }
  | { jobType: 'curriculum'; spaceId: string }
  | { jobType: 'lesson'; spaceId: string; lessonId: string };

export function stagePayload(
  processingJobId: string,
  subject: JobSubject,
  stage: StageName,
  run: number,
): StageJobPayload {
  return { schemaVersion: 1, processingJobId, ...subject, stage, run };
}
