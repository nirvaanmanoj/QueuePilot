"""API request/response shapes (Pydantic).

Validation happens here, at the edge: anything that reaches the service layer
is already well-formed. The database constraints are a second safety net.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models import PRIORITY_DEFAULT, PRIORITY_MAX, PRIORITY_MIN, AttemptOutcome, JobStatus
from app.roles import WORKER_NAME_PATTERN, Role

JOB_TYPE_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$"
MAX_PAYLOAD_BYTES = 64 * 1024
MAX_SCHEDULE_AHEAD = timedelta(days=365)


class JobCreate(BaseModel):
    """Body of POST /jobs."""

    model_config = ConfigDict(
        extra="forbid",  # typos like "priorty" are errors, not silently ignored
        json_schema_extra={
            "examples": [{
                "job_type": "document.process",
                "payload": {"document_id": "doc-001", "pages": 3},
                "priority": 5,
            }]
        },
    )

    job_type: str = Field(pattern=JOB_TYPE_PATTERN, description="Which handler runs the job")
    payload: dict[str, Any] = Field(default_factory=dict, description="Handler input (JSON object)")
    priority: int = Field(
        default=PRIORITY_DEFAULT, ge=PRIORITY_MIN, le=PRIORITY_MAX, description="9 = most urgent"
    )
    run_at: AwareDatetime | None = Field(
        default=None, description="Run no earlier than this (must include a timezone)"
    )
    max_attempts: int | None = Field(default=None, ge=1, le=50)
    timeout_seconds: int | None = Field(default=None, ge=1, le=3600)
    role: Role | None = Field(default=None, description="Only workers with this role may take it")
    assigned_worker: str | None = Field(
        default=None, pattern=WORKER_NAME_PATTERN,
        description="Only this worker may take it; it waits if the worker is offline",
    )

    @model_validator(mode="after")
    def _one_assignment(self) -> JobCreate:
        if self.role and self.assigned_worker:
            raise ValueError("choose a role or a worker, not both")
        return self

    @field_validator("payload")
    @classmethod
    def _payload_size(cls, v: dict[str, Any]) -> dict[str, Any]:
        size = len(json.dumps(v, separators=(",", ":")).encode())
        if size > MAX_PAYLOAD_BYTES:
            raise ValueError(f"payload is {size} bytes; limit is {MAX_PAYLOAD_BYTES}")
        return v

    @field_validator("run_at")
    @classmethod
    def _run_at_not_too_far(cls, v: datetime | None) -> datetime | None:
        if v is not None and v > datetime.now(UTC) + MAX_SCHEDULE_AHEAD:
            raise ValueError("run_at may be at most 365 days in the future")
        return v


IDEMPOTENCY_KEY_PATTERN = r"^[\x21-\x7E]{1,200}$"  # printable ASCII, no spaces


class RetryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    extra_attempts: int = Field(default=3, ge=1, le=20, description="How many more tries to allow")


class AssignRequest(BaseModel):
    """Both omitted = open to anyone."""

    model_config = ConfigDict(extra="forbid")

    role: Role | None = None
    assigned_worker: str | None = Field(default=None, pattern=WORKER_NAME_PATTERN)

    @model_validator(mode="after")
    def _one_assignment(self) -> AssignRequest:
        if self.role and self.assigned_worker:
            raise ValueError("choose a role or a worker, not both")
        return self


class RetryResult(BaseModel):
    retried: int
    job_ids: list[uuid.UUID]


class _ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class AttemptOut(_ORM):
    attempt_number: int
    worker_id: str
    lease_token: int
    started_at: datetime
    finished_at: datetime | None
    outcome: AttemptOutcome | None
    error: str | None
    duration_ms: int | None


class EventOut(_ORM):
    from_status: JobStatus | None
    to_status: JobStatus
    message: str | None
    created_at: datetime


class JobSummary(_ORM):
    """A row in the job list."""

    id: uuid.UUID
    job_type: str
    status: JobStatus
    priority: int
    attempts: int
    max_attempts: int
    run_at: datetime
    created_at: datetime
    updated_at: datetime
    finished_at: datetime | None
    duration_ms: int | None
    last_error: str | None
    dead_lettered_at: datetime | None
    role: str | None
    assigned_worker: str | None
    subject: str | None


class JobDetail(JobSummary):
    """Everything about one job, including its history."""

    payload: dict[str, Any]
    result: dict[str, Any] | None
    timeout_seconds: int
    idempotency_key: str | None
    lease_owner: str | None
    lease_expires_at: datetime | None
    started_at: datetime | None
    attempt_history: list[AttemptOut] = []
    events: list[EventOut] = []


class JobPage(BaseModel):
    items: list[JobSummary]
    next_cursor: str | None = Field(
        description="Pass as ?cursor= to get the next page; null when there are no more"
    )


class RetryStats(BaseModel):
    jobs_with_retries: int = Field(description="Jobs that needed more than one attempt")
    total_retries: int = Field(description="Sum over jobs of (attempts - 1)")
    attempts_by_outcome: dict[AttemptOutcome, int]


class StatsSummary(BaseModel):
    total: int
    by_status: dict[JobStatus, int]
    queue_depth: int = Field(description="Jobs waiting for a worker right now (QUEUED)")
    scheduled: int = Field(description="Jobs waiting for their run_at or retry backoff")
    avg_duration_ms: float | None = Field(description="Mean execution time of completed jobs")
    p95_duration_ms: float | None = Field(description="95th percentile execution time")
    completed_last_minute: int
    retries: RetryStats


class ActivityEvent(BaseModel):
    id: int
    job_id: uuid.UUID
    job_type: str
    from_status: JobStatus | None
    to_status: JobStatus
    message: str | None
    created_at: datetime


class ErrorBody(BaseModel):
    code: str
    message: str
    details: Any | None = None


class ErrorResponse(BaseModel):
    error: ErrorBody
