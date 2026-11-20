"""Readiness against the real services."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from app.api.main import create_app
from app.config import get_settings
from app.db import reset_clients

pytestmark = pytest.mark.integration


def test_ready_when_postgres_and_redis_are_up(engine: Engine) -> None:
    with TestClient(create_app()) as client:
        resp = client.get("/health/ready")
    assert resp.status_code == 200, resp.json()
    assert resp.json()["checks"] == {"database": "ok", "redis": "ok"}


def test_not_ready_when_redis_is_unreachable(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:1/0")  # nothing listens on port 1
    get_settings.cache_clear()
    reset_clients()
    with TestClient(create_app()) as client:
        resp = client.get("/health/ready")
    assert resp.status_code == 503
    assert resp.json()["checks"] == {"database": "ok", "redis": "error"}
