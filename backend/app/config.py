"""Application configuration.

All settings come from environment variables (or a `.env` file at the project
root for local development). Nothing secret has a default value: if
POSTGRES_PASSWORD is missing the app refuses to start instead of silently
using a well-known password.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# backend/app/config.py -> project root is two levels above backend/
PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # General
    app_env: Literal["development", "test", "production"] = "development"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    log_format: Literal["json", "text"] = "json"

    # PostgreSQL
    # 127.0.0.1 rather than "localhost": on Windows, "localhost" tries IPv6 first
    # and waits ~2 s per connection before falling back to IPv4.
    postgres_host: str = "127.0.0.1"
    postgres_port: int = Field(default=5432, ge=1, le=65535)
    postgres_db: str = "queuepilot"
    postgres_user: str = "queuepilot"
    postgres_password: SecretStr  # required: no default on purpose

    # Redis
    redis_url: str = "redis://127.0.0.1:6379/0"
    # Namespace for every Redis key, so environments sharing a server never collide.
    redis_key_prefix: str = Field(default="queuepilot", pattern=r"^[A-Za-z0-9_.-]{1,50}$")

    # API
    api_host: str = "0.0.0.0"
    api_port: int = Field(default=8000, ge=1, le=65535)
    cors_origins: str = "http://localhost:5173"
    # Interface for worker/dispatcher /metrics servers (0.0.0.0 inside Docker).
    metrics_host: str = "127.0.0.1"

    # Worker / queue
    worker_concurrency: int = Field(default=4, ge=1, le=64)
    lease_seconds: int = Field(default=30, ge=3)
    poll_interval_seconds: float = Field(default=2.0, gt=0)
    shutdown_grace_seconds: int = Field(default=20, ge=0)
    # "pool": reuse warm job processes (fast). "process": a fresh process per job
    # (strongest isolation, ~0.8 s slower per job). See app/worker/executor.py.
    executor_mode: Literal["pool", "process"] = "pool"
    pool_max_jobs_per_process: int = Field(default=100, ge=1)
    dispatch_interval_seconds: float = Field(default=1.0, gt=0)

    # Retry defaults
    default_max_attempts: int = Field(default=5, ge=1, le=50)
    default_timeout_seconds: int = Field(default=60, ge=1)
    backoff_base_seconds: float = Field(default=2.0, gt=0)
    backoff_max_seconds: float = Field(default=300.0, gt=0)

    @model_validator(mode="after")
    def _check_consistency(self) -> Settings:
        if self.backoff_max_seconds < self.backoff_base_seconds:
            raise ValueError("BACKOFF_MAX_SECONDS must be >= BACKOFF_BASE_SECONDS")
        return self

    @property
    def lease_renew_interval_seconds(self) -> float:
        """Renew three times per lease so one missed heartbeat is not fatal."""
        return self.lease_seconds / 3

    @property
    def database_url(self) -> str:
        """SQLAlchemy URL using the psycopg (v3) driver."""
        password = self.postgres_password.get_secret_value()
        return (
            f"postgresql+psycopg://{self.postgres_user}:{password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    """Load settings once per process. Tests call `get_settings.cache_clear()`."""
    return Settings()  # type: ignore[call-arg]  # values come from the environment
