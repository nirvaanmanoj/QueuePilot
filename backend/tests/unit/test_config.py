from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.config import Settings


@pytest.fixture(autouse=True)
def _known_password(monkeypatch: pytest.MonkeyPatch) -> None:
    """These tests ignore .env and use a known dummy password."""
    monkeypatch.setenv("POSTGRES_PASSWORD", "test-password")


def test_database_url_is_built_from_parts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("POSTGRES_USER", "alice")
    monkeypatch.setenv("POSTGRES_PASSWORD", "s3cret")
    monkeypatch.setenv("POSTGRES_HOST", "db")
    monkeypatch.setenv("POSTGRES_PORT", "6543")
    monkeypatch.setenv("POSTGRES_DB", "jobs")

    s = Settings(_env_file=None)  # type: ignore[call-arg]

    assert s.database_url == "postgresql+psycopg://alice:s3cret@db:6543/jobs"


def test_password_is_required(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("POSTGRES_PASSWORD", raising=False)
    with pytest.raises(ValidationError, match="postgres_password"):
        Settings(_env_file=None)  # type: ignore[call-arg]


def test_password_is_hidden_when_printed() -> None:
    s = Settings(_env_file=None)  # type: ignore[call-arg]
    assert "test-password" not in repr(s)
    assert "test-password" not in str(s.postgres_password)


@pytest.mark.parametrize(
    ("var", "bad_value"),
    [
        ("WORKER_CONCURRENCY", "0"),
        ("LEASE_SECONDS", "1"),
        ("DEFAULT_MAX_ATTEMPTS", "0"),
        ("LOG_LEVEL", "LOUD"),
        ("POSTGRES_PORT", "70000"),
    ],
)
def test_invalid_values_are_rejected(
    monkeypatch: pytest.MonkeyPatch, var: str, bad_value: str
) -> None:
    monkeypatch.setenv(var, bad_value)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)  # type: ignore[call-arg]


def test_backoff_max_must_not_be_below_base(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BACKOFF_BASE_SECONDS", "10")
    monkeypatch.setenv("BACKOFF_MAX_SECONDS", "5")
    with pytest.raises(ValidationError, match="BACKOFF_MAX_SECONDS"):
        Settings(_env_file=None)  # type: ignore[call-arg]


def test_lease_is_renewed_three_times_per_lease(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LEASE_SECONDS", "30")
    s = Settings(_env_file=None)  # type: ignore[call-arg]
    assert s.lease_renew_interval_seconds == 10


def test_cors_origins_are_split(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CORS_ORIGINS", "http://a.test, http://b.test ,")
    s = Settings(_env_file=None)  # type: ignore[call-arg]
    assert s.cors_origin_list == ["http://a.test", "http://b.test"]
