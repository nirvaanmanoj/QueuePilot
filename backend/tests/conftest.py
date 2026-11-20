"""Shared test setup.

* Tests always use the separate `<db>_test` database and Redis database 15,
  never your dev data.
* Unit tests need no running services; integration tests (tests/integration)
  need PostgreSQL + Redis (`scripts/services.ps1 start` or docker compose).
"""

from __future__ import annotations

import os
from collections.abc import Iterator

import pytest

from app.config import PROJECT_ROOT

os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault("LOG_FORMAT", "text")
os.environ.setdefault("POSTGRES_DB", "queuepilot_test")
# Redis database 15 for tests; the app uses database 0.
os.environ.setdefault("REDIS_URL", "redis://127.0.0.1:6379/15")
# ... and their own key names (Garnet does not fully isolate databases; see signals.py).
os.environ.setdefault("REDIS_KEY_PREFIX", "queuepilot-test")
if "POSTGRES_PASSWORD" not in os.environ and not (PROJECT_ROOT / ".env").exists():
    # No .env (e.g. a fresh checkout): unit tests still run with a dummy value.
    os.environ["POSTGRES_PASSWORD"] = "test-password"

from app.config import get_settings  # noqa: E402
from app.db import reset_clients  # noqa: E402


@pytest.fixture(autouse=True)
def _fresh_settings() -> Iterator[None]:
    """Each test sees settings/clients rebuilt from the current environment."""
    get_settings.cache_clear()
    reset_clients()
    yield
    get_settings.cache_clear()
    reset_clients()
