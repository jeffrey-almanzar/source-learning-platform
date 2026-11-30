"""Typed configuration loaded from the environment (and the repo-root .env for local dev)."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, PostgresDsn, RedisDsn, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

LLMTask = Literal[
    "extract",
    "adjudicate",
    "relate",
    "plan",
    "synthesize",
    "write_lesson",
    "practice",
    "qa",
    "judge",
    "vision",
]


def _repo_root() -> Path | None:
    """The monorepo root (found via the workspace marker file), or None outside the repo."""
    for parent in Path(__file__).resolve().parents:
        if (parent / "pnpm-workspace.yaml").is_file():
            return parent
    return None


def _repo_env_file() -> Path | None:
    """The monorepo's .env for local development.

    Returns None outside the repo (containers, CI), where configuration comes only from the
    real environment.
    """
    root = _repo_root()
    if root is None:
        return None
    env = root / ".env"
    return env if env.is_file() else None


_REPO_ROOT_ENV = _repo_env_file()


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=_REPO_ROOT_ENV,
        env_file_encoding="utf-8",
        extra="ignore",
        # Treat `KEY=` in .env as unset so defaults apply.
        env_ignore_empty=True,
        populate_by_name=True,
    )

    environment: Literal["development", "test", "production"] = Field(
        "development", alias="NODE_ENV"
    )
    log_level: Literal["debug", "info", "warning", "error"] = "info"

    # Least-privilege login user for the AI service (ADR-003).
    database_url: PostgresDsn = Field(alias="AI_DATABASE_URL")
    redis_url: RedisDsn

    s3_endpoint: str | None = None
    s3_region: str = "us-east-1"
    s3_bucket: str = "lp-media"
    s3_access_key_id: str | None = None
    s3_secret_access_key: SecretStr | None = None
    s3_force_path_style: bool = False

    ai_api_host: str = "127.0.0.1"
    ai_api_port: int = Field(8010, ge=1, le=65535)
    ai_service_token: SecretStr = Field(min_length=16)

    ollama_base_url: str = "http://localhost:11434"

    health_check_timeout_s: float = Field(2.0, gt=0)

    # --- pipeline
    queue_prefix: str = Field("bull", pattern=r"^[a-z0-9-]+$")
    work_dir: Path = Path(".data/work")
    io_worker_concurrency: int = Field(2, ge=1, le=16)
    #: ML-class queues run one job at a time locally: models load one after another (ADR-008).
    ml_worker_concurrency: int = Field(1, ge=1, le=8)
    stage_heartbeat_interval_s: float = Field(10.0, gt=0)
    #: Books longer than this are refused (SOURCE_TOO_LARGE); scans of 1,200 pages are ~1 GB.
    max_pages: int = Field(1200, ge=1)
    #: Pages per Docling call; each batch is checkpointed, so a crash loses at most one batch.
    parse_batch_pages: int = Field(25, ge=1, le=200)
    retrieval_chunk_tokens: int = Field(350, ge=100, le=2000)
    analysis_unit_tokens: int = Field(2500, ge=500, le=6000)

    # --- inference (ADR-007, ADR-008)
    #: replay = serve recorded responses from LLM_REPLAY_FIXTURE (tests, CI, stubbed demos).
    llm_backend: Literal["ollama", "replay"] = "ollama"
    llm_replay_fixture: Path | None = None
    #: With LLM_BACKEND=replay: call Ollama for requests missing from the fixture and add them.
    llm_record: bool = False
    llm_keep_alive: str = "10m"
    #: S3 prefix of the content-addressed LLM output cache (tests use a unique one).
    llm_cache_prefix: str = "llm-cache"
    llm_num_ctx: int = Field(8192, ge=2048, le=65536)
    #: Per-task models: the routing table of ADR-007. Hosted providers join in Phase 9.
    model_extract: str = "qwen3:8b"  # higher concept recall than 4B (Spike B, ADR-008)
    model_adjudicate: str = "qwen3:4b"
    model_relate: str = "qwen3:4b"
    model_plan: str = "qwen3:8b"
    model_synthesize: str = "qwen3:8b"
    model_write_lesson: str = "qwen3:8b"
    model_practice: str = "qwen3:4b"
    model_qa: str = "qwen3:4b"
    model_judge: str = "qwen3:8b"
    model_vision: str = "qwen3-vl:4b"
    embedding_model: str = "qwen3-embedding:0.6b"

    otel_exporter_otlp_endpoint: str | None = None

    @model_validator(mode="after")
    def _no_replay_in_production(self) -> "Settings":
        if self.llm_backend == "replay" and self.environment == "production":
            raise ValueError("LLM_BACKEND=replay is for tests and demos, not production")
        if self.llm_backend == "replay" and self.llm_replay_fixture is None:
            raise ValueError("LLM_BACKEND=replay needs LLM_REPLAY_FIXTURE")
        return self

    def model_for(self, task: LLMTask) -> str:
        """The model configured for a pipeline task (ADR-007 routing table)."""
        model: str = getattr(self, f"model_{task}")
        return model

    @property
    def resolved_work_dir(self) -> Path:
        """Relative WORK_DIR values are anchored at the repo root locally (not the cwd)."""
        if self.work_dir.is_absolute():
            return self.work_dir
        return (_repo_root() or Path.cwd()) / self.work_dir


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # values come from the environment
