CREATE TYPE "public"."claim_type" AS ENUM('definition', 'principle', 'recommendation', 'evidence', 'example', 'warning', 'comparison');--> statement-breakpoint
CREATE TYPE "public"."concept_kind" AS ENUM('concept', 'framework', 'technique', 'principle', 'metric', 'term');--> statement-breakpoint
CREATE TYPE "public"."edge_kind" AS ENUM('prerequisite', 'part_of', 'example_of', 'contrasts_with', 'related');--> statement-breakpoint
CREATE TYPE "public"."grounding" AS ENUM('stated', 'synthesis', 'interpretation');--> statement-breakpoint
CREATE TABLE "book_concept_claims" (
	"book_concept_id" uuid NOT NULL,
	"claim_id" bigint NOT NULL,
	"role" "claim_type" NOT NULL,
	CONSTRAINT "book_concept_claims_book_concept_id_claim_id_pk" PRIMARY KEY("book_concept_id","claim_id")
);
--> statement-breakpoint
CREATE TABLE "book_concept_edges" (
	"job_id" uuid NOT NULL,
	"from_id" uuid NOT NULL,
	"to_id" uuid NOT NULL,
	"kind" "edge_kind" NOT NULL,
	"origin" text NOT NULL,
	"weight" real DEFAULT 1 NOT NULL,
	CONSTRAINT "book_concept_edges_from_id_to_id_kind_pk" PRIMARY KEY("from_id","to_id","kind"),
	CONSTRAINT "book_concept_edges_no_self" CHECK ("book_concept_edges"."from_id" <> "book_concept_edges"."to_id")
);
--> statement-breakpoint
CREATE TABLE "book_concepts" (
	"id" uuid PRIMARY KEY NOT NULL,
	"job_id" uuid NOT NULL,
	"source_id" uuid NOT NULL,
	"name" text NOT NULL,
	"normalized_name" text NOT NULL,
	"aliases" text[] DEFAULT '{}'::text[] NOT NULL,
	"kind" "concept_kind" NOT NULL,
	"salience" real NOT NULL,
	"in_graph" boolean NOT NULL,
	"first_block_id" bigint,
	"mention_count" integer NOT NULL,
	"embedding" vector(1024)
);
--> statement-breakpoint
CREATE TABLE "claim_evidence" (
	"claim_id" bigint NOT NULL,
	"block_id" bigint NOT NULL,
	CONSTRAINT "claim_evidence_claim_id_block_id_pk" PRIMARY KEY("claim_id","block_id")
);
--> statement-breakpoint
CREATE TABLE "claims" (
	"id" bigint PRIMARY KEY GENERATED ALWAYS AS IDENTITY (sequence name "claims_id_seq" INCREMENT BY 1 MINVALUE 1 MAXVALUE 9223372036854775807 START WITH 1 CACHE 1),
	"job_id" uuid NOT NULL,
	"source_id" uuid NOT NULL,
	"unit_ordinal" integer NOT NULL,
	"ordinal" integer NOT NULL,
	"text" text NOT NULL,
	"claim_type" "claim_type" NOT NULL,
	"conditions" text,
	"grounding" "grounding" NOT NULL,
	"support" real,
	"embedding" vector(1024),
	CONSTRAINT "claims_grounding" CHECK ("claims"."grounding" IN ('stated', 'interpretation'))
);
--> statement-breakpoint
CREATE TABLE "llm_calls" (
	"id" bigint PRIMARY KEY GENERATED ALWAYS AS IDENTITY (sequence name "llm_calls_id_seq" INCREMENT BY 1 MINVALUE 1 MAXVALUE 9223372036854775807 START WITH 1 CACHE 1),
	"job_id" uuid,
	"stage" text,
	"task" text NOT NULL,
	"provider" text NOT NULL,
	"model" text NOT NULL,
	"prompt_version" text NOT NULL,
	"cache_key" text NOT NULL,
	"cache_hit" boolean NOT NULL,
	"input_tokens" integer,
	"output_tokens" integer,
	"latency_ms" integer NOT NULL,
	"validation_status" text NOT NULL,
	"repair_attempts" smallint NOT NULL,
	"error" text,
	"trace_id" text,
	"created_at" timestamp with time zone DEFAULT now() NOT NULL,
	CONSTRAINT "llm_calls_validation_status" CHECK ("llm_calls"."validation_status" IN ('valid', 'repaired', 'failed'))
);
--> statement-breakpoint
ALTER TABLE "book_concept_claims" ADD CONSTRAINT "book_concept_claims_book_concept_id_book_concepts_id_fk" FOREIGN KEY ("book_concept_id") REFERENCES "public"."book_concepts"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "book_concept_claims" ADD CONSTRAINT "book_concept_claims_claim_id_claims_id_fk" FOREIGN KEY ("claim_id") REFERENCES "public"."claims"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "book_concept_edges" ADD CONSTRAINT "book_concept_edges_job_id_processing_jobs_id_fk" FOREIGN KEY ("job_id") REFERENCES "public"."processing_jobs"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "book_concept_edges" ADD CONSTRAINT "book_concept_edges_from_id_book_concepts_id_fk" FOREIGN KEY ("from_id") REFERENCES "public"."book_concepts"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "book_concept_edges" ADD CONSTRAINT "book_concept_edges_to_id_book_concepts_id_fk" FOREIGN KEY ("to_id") REFERENCES "public"."book_concepts"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "book_concepts" ADD CONSTRAINT "book_concepts_job_id_processing_jobs_id_fk" FOREIGN KEY ("job_id") REFERENCES "public"."processing_jobs"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "book_concepts" ADD CONSTRAINT "book_concepts_source_id_sources_id_fk" FOREIGN KEY ("source_id") REFERENCES "public"."sources"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "book_concepts" ADD CONSTRAINT "book_concepts_first_block_id_source_blocks_id_fk" FOREIGN KEY ("first_block_id") REFERENCES "public"."source_blocks"("id") ON DELETE set null ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "claim_evidence" ADD CONSTRAINT "claim_evidence_claim_id_claims_id_fk" FOREIGN KEY ("claim_id") REFERENCES "public"."claims"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "claim_evidence" ADD CONSTRAINT "claim_evidence_block_id_source_blocks_id_fk" FOREIGN KEY ("block_id") REFERENCES "public"."source_blocks"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "claims" ADD CONSTRAINT "claims_job_id_processing_jobs_id_fk" FOREIGN KEY ("job_id") REFERENCES "public"."processing_jobs"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "claims" ADD CONSTRAINT "claims_source_id_sources_id_fk" FOREIGN KEY ("source_id") REFERENCES "public"."sources"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "llm_calls" ADD CONSTRAINT "llm_calls_job_id_processing_jobs_id_fk" FOREIGN KEY ("job_id") REFERENCES "public"."processing_jobs"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
CREATE INDEX "book_concept_claims_claim_idx" ON "book_concept_claims" USING btree ("claim_id");--> statement-breakpoint
CREATE INDEX "book_concepts_job_idx" ON "book_concepts" USING btree ("job_id","normalized_name");--> statement-breakpoint
CREATE INDEX "claim_evidence_block_idx" ON "claim_evidence" USING btree ("block_id");--> statement-breakpoint
CREATE UNIQUE INDEX "claims_job_order_idx" ON "claims" USING btree ("job_id","unit_ordinal","ordinal");--> statement-breakpoint
CREATE INDEX "llm_calls_job_idx" ON "llm_calls" USING btree ("job_id","stage");