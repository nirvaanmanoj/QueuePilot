"""Input validation for POST /jobs (no services needed)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from app.schemas import MAX_PAYLOAD_BYTES, JobCreate


def test_minimal_request_gets_defaults() -> None:
    job = JobCreate(job_type="document.process")
    assert job.payload == {}
    assert job.priority == 5
    assert job.run_at is None
    assert job.max_attempts is None and job.timeout_seconds is None


@pytest.mark.parametrize("job_type", ["email.send", "doc_v2", "A-1", "x"])
def test_valid_job_types(job_type: str) -> None:
    JobCreate(job_type=job_type)


@pytest.mark.parametrize("job_type", ["", ".hidden", "has space", "semi;colon", "x" * 101, "ünicode"])
def test_invalid_job_types(job_type: str) -> None:
    with pytest.raises(ValidationError):
        JobCreate(job_type=job_type)


@pytest.mark.parametrize("priority", [-1, 10])
def test_priority_out_of_range(priority: int) -> None:
    with pytest.raises(ValidationError):
        JobCreate(job_type="x", priority=priority)


def test_unknown_fields_are_rejected() -> None:
    with pytest.raises(ValidationError, match="priorty"):
        JobCreate.model_validate({"job_type": "x", "priorty": 9})


def test_payload_must_be_an_object() -> None:
    with pytest.raises(ValidationError):
        JobCreate.model_validate({"job_type": "x", "payload": [1, 2, 3]})


def test_oversized_payload_is_rejected() -> None:
    with pytest.raises(ValidationError, match="limit is"):
        JobCreate(job_type="x", payload={"blob": "a" * MAX_PAYLOAD_BYTES})


def test_run_at_without_timezone_is_rejected() -> None:
    with pytest.raises(ValidationError, match="timezone"):
        JobCreate.model_validate({"job_type": "x", "run_at": "2030-01-01T10:00:00"})


def test_run_at_too_far_ahead_is_rejected() -> None:
    with pytest.raises(ValidationError, match="365 days"):
        JobCreate(job_type="x", run_at=datetime.now(UTC) + timedelta(days=400))


@pytest.mark.parametrize(("field", "value"), [
    ("max_attempts", 0), ("max_attempts", 51), ("timeout_seconds", 0), ("timeout_seconds", 3601),
])
def test_retry_settings_bounds(field: str, value: int) -> None:
    with pytest.raises(ValidationError):
        JobCreate.model_validate({"job_type": "x", field: value})
