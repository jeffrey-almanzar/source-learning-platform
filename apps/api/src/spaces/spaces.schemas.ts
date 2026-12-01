import { z } from 'zod';

export const profileSchema = z.object({
  goal: z.string().trim().min(10).max(2000),
  priorKnowledge: z.string().trim().max(2000).optional(),
  depth: z.enum(['overview', 'working', 'deep']).default('working'),
  minutesPerWeek: z.number().int().min(15).max(10_000).optional(),
});
export type ProfileBody = z.infer<typeof profileSchema>;

export const createSpaceSchema = z.object({
  title: z.string().trim().min(1).max(200),
  profile: profileSchema.optional(),
});
export type CreateSpaceBody = z.infer<typeof createSpaceSchema>;

export const listQuerySchema = z.object({
  limit: z.coerce.number().int().min(1).max(100).default(20),
  cursor: z.uuid().optional(),
});
export type ListQuery = z.infer<typeof listQuerySchema>;
