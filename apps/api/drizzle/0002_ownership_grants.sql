-- Foreign keys Drizzle can't declare inline (circular or self references).
ALTER TABLE "sources"
  ADD CONSTRAINT "sources_active_job_fk" FOREIGN KEY ("active_job_id")
  REFERENCES "processing_jobs"("id") ON DELETE SET NULL;--> statement-breakpoint
ALTER TABLE "source_sections"
  ADD CONSTRAINT "source_sections_parent_fk" FOREIGN KEY ("parent_id")
  REFERENCES "source_sections"("id") ON DELETE CASCADE;--> statement-breakpoint
ALTER TABLE "source_blocks"
  ADD CONSTRAINT "source_blocks_footnote_of_fk" FOREIGN KEY ("footnote_of")
  REFERENCES "source_blocks"("id") ON DELETE SET NULL;--> statement-breakpoint
ALTER TABLE "source_chunks"
  ADD CONSTRAINT "source_chunks_block_from_fk" FOREIGN KEY ("block_from")
  REFERENCES "source_blocks"("id") ON DELETE CASCADE;--> statement-breakpoint
ALTER TABLE "source_chunks"
  ADD CONSTRAINT "source_chunks_block_to_fk" FOREIGN KEY ("block_to")
  REFERENCES "source_blocks"("id") ON DELETE CASCADE;--> statement-breakpoint

-- ---------------------------------------------------------------------------------------
-- Write ownership (ADR-003, docs/DATABASE_SCHEMA.md §5), enforced by the database.
-- ---------------------------------------------------------------------------------------

-- NestJS: identity, spaces, sources and uploads, job creation, cancellation and retry.
GRANT SELECT, INSERT, UPDATE, DELETE
  ON users, spaces, learner_profiles, space_sources, sources, upload_sessions, processing_jobs
  TO lp_api_rw;--> statement-breakpoint
GRANT SELECT, INSERT ON processing_stages TO lp_api_rw;--> statement-breakpoint
-- The reconciler repairs stage state; a manual retry resets a failed stage for a new run.
GRANT UPDATE (status, run, attempt, progress, error_code, error_message, finished_at)
  ON processing_stages TO lp_api_rw;--> statement-breakpoint
GRANT SELECT ON source_pages, source_sections, source_blocks, source_index_terms, source_chunks
  TO lp_api_rw;--> statement-breakpoint

-- Python: stage execution, probe metadata, job transitions, parse artifacts.
GRANT SELECT ON users, spaces, space_sources, sources, processing_jobs, processing_stages
  TO lp_ai_rw;--> statement-breakpoint
GRANT UPDATE (status, checksum_sha256, page_count, language, pdf_metadata, active_job_id, updated_at)
  ON sources TO lp_ai_rw;--> statement-breakpoint
GRANT UPDATE (status, current_stage, started_at, finished_at, error_code, error_message, updated_at)
  ON processing_jobs TO lp_ai_rw;--> statement-breakpoint
GRANT UPDATE ON processing_stages TO lp_ai_rw;--> statement-breakpoint
GRANT SELECT, INSERT, UPDATE, DELETE
  ON source_pages, source_sections, source_blocks, source_index_terms, source_chunks
  TO lp_ai_rw;--> statement-breakpoint
-- Identity columns (source_blocks.id, source_chunks.id) draw from sequences.
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO lp_ai_rw;
