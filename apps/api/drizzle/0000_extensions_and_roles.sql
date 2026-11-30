-- Phase 1: extensions the schema in docs/DATABASE_SCHEMA.md depends on.
CREATE EXTENSION IF NOT EXISTS citext;--> statement-breakpoint
CREATE EXTENSION IF NOT EXISTS vector;--> statement-breakpoint
CREATE EXTENSION IF NOT EXISTS pgcrypto;--> statement-breakpoint

-- ---------------------------------------------------------------------------------------
-- Write ownership by bounded context (ADR-003), enforced by the database, not by convention.
-- Group roles (NOLOGIN) hold the privileges; login users are attached by `db:migrate`
-- (passwords come from the environment, never from migrations).
--   lp_api_rw : NestJS. Identity, spaces, sources, jobs, learner state, conversations.
--   lp_ai_rw  : Python. Stage execution and AI artifacts (blocks, claims, concepts, lessons…).
-- Every migration that creates a table adds its grants (docs/DATABASE_SCHEMA.md §5).
-- ---------------------------------------------------------------------------------------
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'lp_api_rw') THEN
    CREATE ROLE lp_api_rw NOLOGIN;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'lp_ai_rw') THEN
    CREATE ROLE lp_ai_rw NOLOGIN;
  END IF;
END
$$;--> statement-breakpoint

GRANT USAGE ON SCHEMA public TO lp_api_rw, lp_ai_rw;
