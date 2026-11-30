/**
 * Drizzle table definitions: the single source of truth for the schema (ADR-027).
 * `pnpm db:generate` turns changes into reviewable SQL in ./drizzle.
 * The full target schema, and the phase each table arrives in: docs/DATABASE_SCHEMA.md.
 *
 * Write ownership (ADR-003, enforced by DB grants):
 *   N = NestJS (group role lp_api_rw), P = Python AI service (group role lp_ai_rw).
 *
 * Phase 1 has no tables yet: migration 0000 enables extensions and creates the group roles.
 */
export {};
