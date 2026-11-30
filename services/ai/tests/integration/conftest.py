"""Fixtures for integration tests: real Postgres (migrated), Redis and S3 storage.

Run with `uv run pytest -m integration` after `make infra && make migrate`.
Pipeline fixtures (sources, jobs, stage runner) arrive with the source job in Phase 2.
"""
