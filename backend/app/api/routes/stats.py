"""Read-only monitoring endpoints used by the dashboard."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.db import get_db
from app.errors import NotFoundError
from app.handlers import registered_job_types
from app.handlers.catalog import CATALOG, TaskType
from app.handlers.examples import make_example
from app.models import JobStatus
from app.schemas import ActivityEvent, RetryStats, StatsSummary
from app.services import queries

router = APIRouter(tags=["monitoring"])

DbSession = Annotated[Session, Depends(get_db)]


@router.get("/stats/summary", response_model=StatsSummary, summary="Counts, timings and retry statistics")
def summary(db: DbSession) -> StatsSummary:
    counts = queries.status_counts(db)
    avg_ms, p95_ms = queries.duration_stats(db)
    jobs_with_retries, total_retries, by_outcome = queries.retry_stats(db)
    return StatsSummary(
        total=sum(counts.values()),
        by_status=counts,
        queue_depth=counts[JobStatus.QUEUED],
        scheduled=counts[JobStatus.PENDING] + counts[JobStatus.RETRYING],
        avg_duration_ms=avg_ms,
        p95_duration_ms=p95_ms,
        completed_last_minute=queries.completed_since(db, 60),
        retries=RetryStats(
            jobs_with_retries=jobs_with_retries,
            total_retries=total_retries,
            attempts_by_outcome=by_outcome,
        ),
    )


@router.get("/events/recent", response_model=list[ActivityEvent], summary="Latest status changes, all jobs")
def recent_events(
    db: DbSession, limit: Annotated[int, Query(ge=1, le=200)] = 50
) -> list[ActivityEvent]:
    return [ActivityEvent.model_validate(dict(r)) for r in queries.recent_events(db, limit)]


@router.get("/task-types", response_model=list[TaskType], summary="Task forms and examples for the website")
def task_types() -> list[TaskType]:
    return CATALOG


@router.get("/task-types/{job_type}/example", response_model=dict[str, Any],
            summary="A made-up example, new for each n")
def task_example(job_type: str, n: Annotated[int, Query(ge=0, le=10**9)] = 0) -> dict[str, Any]:
    example = make_example(job_type, n)
    if example is None:
        raise NotFoundError(f"no example for {job_type!r}")
    return example


@router.get("/job-types", response_model=list[str], summary="Registered job types")
def job_types() -> list[str]:
    return registered_job_types()
