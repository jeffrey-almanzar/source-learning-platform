CREATE TYPE "public"."block_kind" AS ENUM('paragraph', 'heading', 'list_item', 'table', 'figure', 'caption', 'footnote', 'quote', 'code', 'equation', 'sidebar');--> statement-breakpoint
CREATE TYPE "public"."depth_level" AS ENUM('overview', 'working', 'deep');--> statement-breakpoint
CREATE TYPE "public"."job_status" AS ENUM('queued', 'running', 'succeeded', 'failed', 'cancelled');--> statement-breakpoint
CREATE TYPE "public"."job_type" AS ENUM('source', 'curriculum', 'lesson');--> statement-breakpoint
CREATE TYPE "public"."section_role" AS ENUM('front_matter', 'body', 'back_matter', 'index', 'bibliography');--> statement-breakpoint
CREATE TYPE "public"."source_format" AS ENUM('pdf', 'epub', 'markdown', 'text');--> statement-breakpoint
CREATE TYPE "public"."source_status" AS ENUM('uploading', 'uploaded', 'processing', 'ready', 'failed');--> statement-breakpoint
CREATE TYPE "public"."space_status" AS ENUM('draft', 'building', 'ready', 'stale');--> statement-breakpoint
CREATE TYPE "public"."stage_status" AS ENUM('pending', 'running', 'succeeded', 'failed', 'skipped');--> statement-breakpoint
CREATE TYPE "public"."upload_status" AS ENUM('in_progress', 'completed', 'aborted', 'expired');--> statement-breakpoint
CREATE TYPE "public"."user_role" AS ENUM('user', 'admin');--> statement-breakpoint
CREATE TABLE "learner_profiles" (
	"id" uuid PRIMARY KEY NOT NULL,
	"space_id" uuid NOT NULL,
	"version" integer NOT NULL,
	"goal" text NOT NULL,
	"prior_knowledge" text,
	"depth" "depth_level" DEFAULT 'working' NOT NULL,
	"minutes_per_week" integer,
	"created_at" timestamp with time zone DEFAULT now() NOT NULL
);
--> statement-breakpoint
CREATE TABLE "processing_jobs" (
	"id" uuid PRIMARY KEY NOT NULL,
	"job_type" "job_type" NOT NULL,
	"source_id" uuid,
	"space_id" uuid,
	"lesson_id" uuid,
	"requested_by" uuid,
	"idempotency_key" text NOT NULL,
	"pipeline_version" text NOT NULL,
	"config" jsonb NOT NULL,
	"status" "job_status" DEFAULT 'queued' NOT NULL,
	"current_stage" text,
	"cancel_requested_at" timestamp with time zone,
	"error_code" text,
	"error_message" text,
	"queued_at" timestamp with time zone DEFAULT now() NOT NULL,
	"started_at" timestamp with time zone,
	"finished_at" timestamp with time zone,
	"created_at" timestamp with time zone DEFAULT now() NOT NULL,
	"updated_at" timestamp with time zone DEFAULT now() NOT NULL,
	CONSTRAINT "processing_jobs_subject" CHECK (("processing_jobs"."job_type" = 'source' AND "processing_jobs"."source_id" IS NOT NULL AND "processing_jobs"."space_id" IS NULL)
        OR ("processing_jobs"."job_type" = 'curriculum' AND "processing_jobs"."space_id" IS NOT NULL AND "processing_jobs"."source_id" IS NULL)
        OR ("processing_jobs"."job_type" = 'lesson' AND "processing_jobs"."space_id" IS NOT NULL AND "processing_jobs"."lesson_id" IS NOT NULL))
);
--> statement-breakpoint
CREATE TABLE "processing_stages" (
	"id" uuid PRIMARY KEY NOT NULL,
	"job_id" uuid NOT NULL,
	"stage" text NOT NULL,
	"position" smallint NOT NULL,
	"status" "stage_status" DEFAULT 'pending' NOT NULL,
	"run" smallint DEFAULT 1 NOT NULL,
	"attempt" smallint DEFAULT 0 NOT NULL,
	"progress" smallint DEFAULT 0 NOT NULL,
	"heartbeat_at" timestamp with time zone,
	"started_at" timestamp with time zone,
	"finished_at" timestamp with time zone,
	"duration_ms" integer,
	"error_code" text,
	"error_message" text,
	"metrics" jsonb,
	"output_prefix" text,
	CONSTRAINT "processing_stages_progress_range" CHECK ("processing_stages"."progress" BETWEEN 0 AND 100)
);
--> statement-breakpoint
CREATE TABLE "source_blocks" (
	"id" bigint PRIMARY KEY GENERATED ALWAYS AS IDENTITY (sequence name "source_blocks_id_seq" INCREMENT BY 1 MINVALUE 1 MAXVALUE 9223372036854775807 START WITH 1 CACHE 1),
	"job_id" uuid NOT NULL,
	"source_id" uuid NOT NULL,
	"section_id" uuid NOT NULL,
	"ordinal" integer NOT NULL,
	"kind" "block_kind" NOT NULL,
	"text" text NOT NULL,
	"page_start" integer NOT NULL,
	"page_end" integer NOT NULL,
	"page_label" text,
	"bboxes" jsonb NOT NULL,
	"locator" jsonb,
	"token_count" integer NOT NULL,
	"ocr" boolean DEFAULT false NOT NULL,
	"ocr_confidence" real,
	"footnote_of" bigint,
	CONSTRAINT "source_blocks_page_order" CHECK ("source_blocks"."page_end" >= "source_blocks"."page_start")
);
--> statement-breakpoint
CREATE TABLE "source_chunks" (
	"id" bigint PRIMARY KEY GENERATED ALWAYS AS IDENTITY (sequence name "source_chunks_id_seq" INCREMENT BY 1 MINVALUE 1 MAXVALUE 9223372036854775807 START WITH 1 CACHE 1),
	"job_id" uuid NOT NULL,
	"source_id" uuid NOT NULL,
	"section_id" uuid NOT NULL,
	"ordinal" integer NOT NULL,
	"block_from" bigint NOT NULL,
	"block_to" bigint NOT NULL,
	"text" text NOT NULL,
	"token_count" integer NOT NULL,
	"embedding" vector(1024),
	"tsv" "tsvector" GENERATED ALWAYS AS (to_tsvector('english'::regconfig, text)) STORED
);
--> statement-breakpoint
CREATE TABLE "source_index_terms" (
	"job_id" uuid NOT NULL,
	"term" text NOT NULL,
	"page_labels" text[] NOT NULL,
	CONSTRAINT "source_index_terms_job_id_term_pk" PRIMARY KEY("job_id","term")
);
--> statement-breakpoint
CREATE TABLE "source_pages" (
	"job_id" uuid NOT NULL,
	"page_index" integer NOT NULL,
	"page_label" text,
	"width_pt" real NOT NULL,
	"height_pt" real NOT NULL,
	"has_text_layer" boolean NOT NULL,
	"ocr_used" boolean DEFAULT false NOT NULL,
	"ocr_confidence" real,
	"parse_status" text DEFAULT 'ok' NOT NULL,
	CONSTRAINT "source_pages_job_id_page_index_pk" PRIMARY KEY("job_id","page_index"),
	CONSTRAINT "source_pages_parse_status" CHECK ("source_pages"."parse_status" IN ('ok', 'partial', 'failed'))
);
--> statement-breakpoint
CREATE TABLE "source_sections" (
	"id" uuid PRIMARY KEY NOT NULL,
	"job_id" uuid NOT NULL,
	"source_id" uuid NOT NULL,
	"parent_id" uuid,
	"ordinal" integer NOT NULL,
	"level" smallint NOT NULL,
	"title" text NOT NULL,
	"path" text[] NOT NULL,
	"role" "section_role" DEFAULT 'body' NOT NULL,
	"page_start" integer NOT NULL,
	"page_end" integer NOT NULL
);
--> statement-breakpoint
CREATE TABLE "sources" (
	"id" uuid PRIMARY KEY NOT NULL,
	"owner_id" uuid NOT NULL,
	"title" text NOT NULL,
	"authors" text[],
	"format" "source_format" NOT NULL,
	"status" "source_status" DEFAULT 'uploading' NOT NULL,
	"original_filename" text,
	"storage_key" text,
	"size_bytes" bigint,
	"checksum_sha256" "bytea",
	"page_count" integer,
	"language" text,
	"pdf_metadata" jsonb,
	"active_job_id" uuid,
	"created_at" timestamp with time zone DEFAULT now() NOT NULL,
	"updated_at" timestamp with time zone DEFAULT now() NOT NULL,
	"deleted_at" timestamp with time zone,
	CONSTRAINT "sources_size_nonneg" CHECK ("sources"."size_bytes" >= 0)
);
--> statement-breakpoint
CREATE TABLE "space_sources" (
	"space_id" uuid NOT NULL,
	"source_id" uuid NOT NULL,
	"added_at" timestamp with time zone DEFAULT now() NOT NULL,
	CONSTRAINT "space_sources_space_id_source_id_pk" PRIMARY KEY("space_id","source_id")
);
--> statement-breakpoint
CREATE TABLE "spaces" (
	"id" uuid PRIMARY KEY NOT NULL,
	"owner_id" uuid NOT NULL,
	"title" text NOT NULL,
	"status" "space_status" DEFAULT 'draft' NOT NULL,
	"active_curriculum_id" uuid,
	"hosted_tasks" text[] DEFAULT '{}'::text[] NOT NULL,
	"created_at" timestamp with time zone DEFAULT now() NOT NULL,
	"updated_at" timestamp with time zone DEFAULT now() NOT NULL,
	"deleted_at" timestamp with time zone
);
--> statement-breakpoint
CREATE TABLE "upload_sessions" (
	"id" uuid PRIMARY KEY NOT NULL,
	"source_id" uuid NOT NULL,
	"s3_upload_id" text NOT NULL,
	"storage_key" text NOT NULL,
	"part_size_bytes" integer NOT NULL,
	"total_parts" integer NOT NULL,
	"status" "upload_status" DEFAULT 'in_progress' NOT NULL,
	"expires_at" timestamp with time zone NOT NULL,
	"completed_at" timestamp with time zone,
	"created_at" timestamp with time zone DEFAULT now() NOT NULL,
	CONSTRAINT "upload_sessions_parts_range" CHECK ("upload_sessions"."total_parts" BETWEEN 1 AND 10000)
);
--> statement-breakpoint
CREATE TABLE "users" (
	"id" uuid PRIMARY KEY NOT NULL,
	"email" "citext" NOT NULL,
	"password_hash" text,
	"display_name" text,
	"role" "user_role" DEFAULT 'user' NOT NULL,
	"created_at" timestamp with time zone DEFAULT now() NOT NULL,
	"updated_at" timestamp with time zone DEFAULT now() NOT NULL,
	CONSTRAINT "users_email_unique" UNIQUE("email")
);
--> statement-breakpoint
ALTER TABLE "learner_profiles" ADD CONSTRAINT "learner_profiles_space_id_spaces_id_fk" FOREIGN KEY ("space_id") REFERENCES "public"."spaces"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "processing_jobs" ADD CONSTRAINT "processing_jobs_source_id_sources_id_fk" FOREIGN KEY ("source_id") REFERENCES "public"."sources"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "processing_jobs" ADD CONSTRAINT "processing_jobs_space_id_spaces_id_fk" FOREIGN KEY ("space_id") REFERENCES "public"."spaces"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "processing_jobs" ADD CONSTRAINT "processing_jobs_requested_by_users_id_fk" FOREIGN KEY ("requested_by") REFERENCES "public"."users"("id") ON DELETE set null ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "processing_stages" ADD CONSTRAINT "processing_stages_job_id_processing_jobs_id_fk" FOREIGN KEY ("job_id") REFERENCES "public"."processing_jobs"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "source_blocks" ADD CONSTRAINT "source_blocks_job_id_processing_jobs_id_fk" FOREIGN KEY ("job_id") REFERENCES "public"."processing_jobs"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "source_blocks" ADD CONSTRAINT "source_blocks_source_id_sources_id_fk" FOREIGN KEY ("source_id") REFERENCES "public"."sources"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "source_blocks" ADD CONSTRAINT "source_blocks_section_id_source_sections_id_fk" FOREIGN KEY ("section_id") REFERENCES "public"."source_sections"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "source_chunks" ADD CONSTRAINT "source_chunks_job_id_processing_jobs_id_fk" FOREIGN KEY ("job_id") REFERENCES "public"."processing_jobs"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "source_chunks" ADD CONSTRAINT "source_chunks_source_id_sources_id_fk" FOREIGN KEY ("source_id") REFERENCES "public"."sources"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "source_chunks" ADD CONSTRAINT "source_chunks_section_id_source_sections_id_fk" FOREIGN KEY ("section_id") REFERENCES "public"."source_sections"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "source_index_terms" ADD CONSTRAINT "source_index_terms_job_id_processing_jobs_id_fk" FOREIGN KEY ("job_id") REFERENCES "public"."processing_jobs"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "source_pages" ADD CONSTRAINT "source_pages_job_id_processing_jobs_id_fk" FOREIGN KEY ("job_id") REFERENCES "public"."processing_jobs"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "source_sections" ADD CONSTRAINT "source_sections_job_id_processing_jobs_id_fk" FOREIGN KEY ("job_id") REFERENCES "public"."processing_jobs"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "source_sections" ADD CONSTRAINT "source_sections_source_id_sources_id_fk" FOREIGN KEY ("source_id") REFERENCES "public"."sources"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "sources" ADD CONSTRAINT "sources_owner_id_users_id_fk" FOREIGN KEY ("owner_id") REFERENCES "public"."users"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "space_sources" ADD CONSTRAINT "space_sources_space_id_spaces_id_fk" FOREIGN KEY ("space_id") REFERENCES "public"."spaces"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "space_sources" ADD CONSTRAINT "space_sources_source_id_sources_id_fk" FOREIGN KEY ("source_id") REFERENCES "public"."sources"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "spaces" ADD CONSTRAINT "spaces_owner_id_users_id_fk" FOREIGN KEY ("owner_id") REFERENCES "public"."users"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "upload_sessions" ADD CONSTRAINT "upload_sessions_source_id_sources_id_fk" FOREIGN KEY ("source_id") REFERENCES "public"."sources"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
CREATE UNIQUE INDEX "learner_profiles_space_version_idx" ON "learner_profiles" USING btree ("space_id","version");--> statement-breakpoint
CREATE UNIQUE INDEX "processing_jobs_idempotency_idx" ON "processing_jobs" USING btree ("job_type","idempotency_key");--> statement-breakpoint
CREATE UNIQUE INDEX "processing_jobs_one_active_source_idx" ON "processing_jobs" USING btree ("source_id") WHERE "processing_jobs"."job_type" = 'source' AND "processing_jobs"."status" IN ('queued', 'running');--> statement-breakpoint
CREATE UNIQUE INDEX "processing_jobs_one_active_curriculum_idx" ON "processing_jobs" USING btree ("space_id") WHERE "processing_jobs"."job_type" = 'curriculum' AND "processing_jobs"."status" IN ('queued', 'running');--> statement-breakpoint
CREATE INDEX "processing_jobs_source_idx" ON "processing_jobs" USING btree ("source_id","created_at" DESC NULLS LAST);--> statement-breakpoint
CREATE INDEX "processing_jobs_active_idx" ON "processing_jobs" USING btree ("status") WHERE "processing_jobs"."status" IN ('queued', 'running');--> statement-breakpoint
CREATE UNIQUE INDEX "processing_stages_job_stage_idx" ON "processing_stages" USING btree ("job_id","stage");--> statement-breakpoint
CREATE INDEX "processing_stages_running_idx" ON "processing_stages" USING btree ("heartbeat_at") WHERE "processing_stages"."status" = 'running';--> statement-breakpoint
CREATE UNIQUE INDEX "source_blocks_job_ordinal_idx" ON "source_blocks" USING btree ("job_id","ordinal");--> statement-breakpoint
CREATE INDEX "source_blocks_section_idx" ON "source_blocks" USING btree ("section_id","ordinal");--> statement-breakpoint
CREATE UNIQUE INDEX "source_chunks_job_ordinal_idx" ON "source_chunks" USING btree ("job_id","ordinal");--> statement-breakpoint
CREATE INDEX "source_chunks_tsv_idx" ON "source_chunks" USING gin ("tsv");--> statement-breakpoint
CREATE UNIQUE INDEX "source_sections_job_ordinal_idx" ON "source_sections" USING btree ("job_id","ordinal");--> statement-breakpoint
CREATE UNIQUE INDEX "sources_owner_checksum_idx" ON "sources" USING btree ("owner_id","checksum_sha256") WHERE "sources"."deleted_at" IS NULL AND "sources"."checksum_sha256" IS NOT NULL;--> statement-breakpoint
CREATE INDEX "sources_owner_idx" ON "sources" USING btree ("owner_id","id" DESC NULLS LAST) WHERE "sources"."deleted_at" IS NULL;--> statement-breakpoint
CREATE INDEX "space_sources_source_idx" ON "space_sources" USING btree ("source_id");--> statement-breakpoint
CREATE INDEX "spaces_owner_idx" ON "spaces" USING btree ("owner_id","id" DESC NULLS LAST) WHERE "spaces"."deleted_at" IS NULL;--> statement-breakpoint
CREATE UNIQUE INDEX "upload_sessions_one_active_idx" ON "upload_sessions" USING btree ("source_id") WHERE "upload_sessions"."status" = 'in_progress';--> statement-breakpoint
CREATE INDEX "upload_sessions_expiry_idx" ON "upload_sessions" USING btree ("expires_at") WHERE "upload_sessions"."status" = 'in_progress';