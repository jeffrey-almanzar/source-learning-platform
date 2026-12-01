import { z } from 'zod';

export const createSourceSchema = z.object({
  filename: z.string().trim().min(1).max(255),
  sizeBytes: z.number().int().positive(),
  contentType: z.string().trim().min(1).max(100),
  /** Hex SHA-256 of the file, computed by the client: the same file is never processed twice (ADR-023). */
  sha256: z.string().trim().length(64),
  title: z.string().trim().min(1).max(300).optional(),
});
export type CreateSourceBody = z.infer<typeof createSourceSchema>;

export const signPartsSchema = z.object({
  // Batch signing: the browser asks for URLs for the next parts it is about to upload.
  partNumbers: z.array(z.number().int().min(1).max(10_000)).min(1).max(100),
});
export type SignPartsBody = z.infer<typeof signPartsSchema>;

export const completeUploadSchema = z.object({
  parts: z
    .array(
      z.object({
        partNumber: z.number().int().min(1).max(10_000),
        etag: z.string().min(1).max(200),
      }),
    )
    .min(1)
    .max(10_000),
});
export type CompleteUploadBody = z.infer<typeof completeUploadSchema>;

export const idempotencyKeySchema = z
  .string({ error: 'the Idempotency-Key header is required' })
  .trim()
  .min(8)
  .max(200);
