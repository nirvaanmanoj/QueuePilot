"""The request fingerprint decides 'same request' vs 'key reused for something else'."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

from app.schemas import JobCreate
from app.services.submission import request_fingerprint


def fp(**kw: object) -> str:
    kw.setdefault("job_type", "demo.echo")
    return request_fingerprint(JobCreate.model_validate(kw))


def test_identical_requests_match() -> None:
    assert fp(payload={"a": 1}) == fp(payload={"a": 1})


def test_payload_key_order_does_not_matter() -> None:
    assert fp(payload={"a": 1, "b": {"x": 1, "y": 2}}) == fp(payload={"b": {"y": 2, "x": 1}, "a": 1})


def test_same_instant_in_different_timezones_matches() -> None:
    t = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    plus2 = t.astimezone(timezone(timedelta(hours=2)))
    assert fp(run_at=t.isoformat()) == fp(run_at=plus2.isoformat())


def test_any_meaningful_difference_changes_it() -> None:
    base = fp(payload={"a": 1})
    assert fp(payload={"a": 2}) != base
    assert fp(payload={"a": 1}, priority=9) != base
    assert fp(payload={"a": 1}, max_attempts=2) != base
    assert fp(payload={"a": 1}, timeout_seconds=5) != base
    assert fp(job_type="demo.sleep", payload={"a": 1}) != base


def test_explicit_default_differs_from_omitted() -> None:
    """Omitted max_attempts means 'server default', which could change; keep them distinct."""
    assert fp() != fp(max_attempts=5)
