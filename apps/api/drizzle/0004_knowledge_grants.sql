-- Write ownership for the per-book knowledge layer (ADR-003, docs/DATABASE_SCHEMA.md §5):
-- the AI service writes it, the API reads it (citations, the space view, Q&A later).
GRANT SELECT, INSERT, UPDATE, DELETE
  ON claims, claim_evidence, book_concepts, book_concept_claims, book_concept_edges
  TO lp_ai_rw;--> statement-breakpoint
GRANT SELECT, INSERT ON llm_calls TO lp_ai_rw;--> statement-breakpoint
GRANT SELECT
  ON claims, claim_evidence, book_concepts, book_concept_claims, book_concept_edges, llm_calls
  TO lp_api_rw;--> statement-breakpoint
-- Identity columns of the new tables (claims.id, llm_calls.id).
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO lp_ai_rw;
