"""The AI service's own credentials reach real Postgres, Redis and S3 (runs in CI; no Ollama)."""

import psycopg
import pytest
from redis.asyncio import Redis

from lp_ai.config import Settings
from lp_ai.infra.storage import Storage

pytestmark = pytest.mark.integration


@pytest.fixture
def settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # from env / repo .env


async def test_postgres_login_role_is_least_privilege(settings: Settings) -> None:
    async with await psycopg.AsyncConnection.connect(str(settings.database_url)) as conn:
        cur = await conn.execute(
            "SELECT pg_has_role(current_user, 'lp_ai_rw', 'member'), rolsuper "
            "FROM pg_roles WHERE rolname = current_user"
        )
        member, superuser = await cur.fetchone() or (False, True)
    assert member, "the AI service must log in as a member of lp_ai_rw (ADR-003)"
    assert not superuser


async def test_redis_reachable(settings: Settings) -> None:
    redis = Redis.from_url(str(settings.redis_url))
    try:
        assert await redis.ping()
    finally:
        await redis.aclose()


def test_storage_bucket_reachable(settings: Settings) -> None:
    storage = Storage(settings)
    storage._client.head_bucket(Bucket=settings.s3_bucket)  # a raw HeadBucket is the point
