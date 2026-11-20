"""Health endpoints with dependencies faked (no services needed)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import __version__
from app.api.main import create_app
from app.api.routes import health


def _ok() -> None:
    return None


def _down() -> None:
    raise ConnectionError("connection refused")


def _client() -> TestClient:
    return TestClient(create_app())


def test_liveness_returns_ok_without_touching_dependencies(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(health, "check_database", _down)
    monkeypatch.setattr(health, "check_redis", _down)
    with _client() as client:
        resp = client.get("/health/live")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


def test_readiness_ok_when_all_dependencies_up(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(health, "check_database", _ok)
    monkeypatch.setattr(health, "check_redis", _ok)
    with _client() as client:
        resp = client.get("/health/ready")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "checks": {"database": "ok", "redis": "ok"}}


@pytest.mark.parametrize(("db_check", "redis_check", "expected"), [
    (_down, _ok, {"database": "error", "redis": "ok"}),
    (_ok, _down, {"database": "ok", "redis": "error"}),
    (_down, _down, {"database": "error", "redis": "error"}),
])
def test_readiness_is_503_when_a_dependency_is_down(
    monkeypatch: pytest.MonkeyPatch, db_check: object, redis_check: object, expected: dict[str, str]
) -> None:
    monkeypatch.setattr(health, "check_database", db_check)
    monkeypatch.setattr(health, "check_redis", redis_check)
    with _client() as client:
        resp = client.get("/health/ready")
    assert resp.status_code == 503
    assert resp.json() == {"status": "degraded", "checks": expected}


def test_root_reports_version() -> None:
    with _client() as client:
        resp = client.get("/")
    assert resp.json() == {"service": "queuepilot", "version": __version__}


def test_unknown_route_is_404() -> None:
    with _client() as client:
        assert client.get("/nope").status_code == 404
