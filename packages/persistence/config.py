"""Environment-driven settings shared by the API and worker processes."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def normalize_database_url(url: str) -> str:
    """Use the psycopg 3 SQLAlchemy driver for standard PostgreSQL URLs."""
    url = url.strip()
    for prefix in ("postgresql://", "postgres://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


def _bool_env(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _int_env(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return int(raw)


def _float_env(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return float(raw)


@dataclass(frozen=True)
class Settings:
    """Phase 2 runtime settings; production auth/storage remain product decisions."""

    database_url: str = "postgresql+psycopg://careerpilot:careerpilot_dev_only@localhost:5432/careerpilot"
    redis_url: str = "redis://localhost:6379/0"
    storage_dir: Path = Path("data/storage")
    queue_prefix: str = "careerpilot"
    max_upload_bytes: int = 50 * 1024 * 1024
    session_ttl_hours: int = 24
    cookie_secure: bool = False
    allow_registration: bool = True
    worker_max_attempts: int = 3
    worker_retry_base_seconds: float = 2.0
    worker_poll_timeout: float = 1.0
    job_timeout_seconds: int = 120
    job_memory_mb: int = 1536
    worker_stale_seconds: int = 180
    auth_rate_limit_per_minute: int = 30
    upload_rate_limit_per_minute: int = 60
    retention_days: int = 365
    job_search_timeout_seconds: float = 15.0
    job_search_max_results: int = 50
    adzuna_app_id: str | None = None
    adzuna_app_key: str | None = None
    adzuna_country: str = "gb"
    rapidapi_key: str | None = None

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            database_url=normalize_database_url(
                os.environ.get("DATABASE_URL", cls.database_url)
            ),
            redis_url=os.environ.get("REDIS_URL", cls.redis_url),
            storage_dir=Path(os.environ.get("STORAGE_DIR", str(cls.storage_dir))),
            queue_prefix=os.environ.get("QUEUE_PREFIX", cls.queue_prefix),
            max_upload_bytes=_int_env("MAX_UPLOAD_BYTES", cls.max_upload_bytes),
            session_ttl_hours=_int_env("SESSION_TTL_HOURS", cls.session_ttl_hours),
            cookie_secure=_bool_env("COOKIE_SECURE", cls.cookie_secure),
            allow_registration=_bool_env("ALLOW_REGISTRATION", cls.allow_registration),
            worker_max_attempts=_int_env("WORKER_MAX_ATTEMPTS", cls.worker_max_attempts),
            worker_retry_base_seconds=_float_env(
                "WORKER_RETRY_BASE_SECONDS", cls.worker_retry_base_seconds
            ),
            worker_poll_timeout=_float_env("WORKER_POLL_TIMEOUT", cls.worker_poll_timeout),
            job_timeout_seconds=_int_env("JOB_TIMEOUT_SECONDS", cls.job_timeout_seconds),
            job_memory_mb=_int_env("JOB_MEMORY_MB", cls.job_memory_mb),
            worker_stale_seconds=_int_env("WORKER_STALE_SECONDS", cls.worker_stale_seconds),
            auth_rate_limit_per_minute=_int_env(
                "AUTH_RATE_LIMIT_PER_MINUTE", cls.auth_rate_limit_per_minute
            ),
            upload_rate_limit_per_minute=_int_env(
                "UPLOAD_RATE_LIMIT_PER_MINUTE", cls.upload_rate_limit_per_minute
            ),
            retention_days=_int_env("RETENTION_DAYS", cls.retention_days),
            job_search_timeout_seconds=_float_env(
                "JOB_SEARCH_TIMEOUT_SECONDS", cls.job_search_timeout_seconds
            ),
            job_search_max_results=_int_env(
                "JOB_SEARCH_MAX_RESULTS", cls.job_search_max_results
            ),
            adzuna_app_id=os.environ.get("ADZUNA_APP_ID") or None,
            adzuna_app_key=os.environ.get("ADZUNA_APP_KEY") or None,
            adzuna_country=os.environ.get("ADZUNA_COUNTRY", cls.adzuna_country) or "gb",
            rapidapi_key=os.environ.get("RAPIDAPI_KEY") or None,
        )
