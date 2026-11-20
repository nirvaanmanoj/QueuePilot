"""Dead-letter queue: jobs that exhausted their retries and need a human.

The DLQ is not a separate table: it is `status = 'DEAD'` (plus
dead_lettered_at). One source of truth means a job can never be "in the DLQ"
and "running" at the same time because two tables disagreed.
"""

from __future__ import annotations

from typing import Annotated

import redis
from fastapi import APIRouter, Body, Depends, Query
from sqlalchemy.orm import Session

from app.db import get_db, get_redis
from app.models import JobStatus
from app.queue.signals import notify_jobs_available
from app.schemas import JobPage, JobSummary, RetryRequest, RetryResult
from app.services import queries
from app.services.retry import retry_many

router = APIRouter(prefix="/dead-letter", tags=["dead-letter"])


@router.get("", response_model=JobPage, summary="List dead-lettered jobs, newest first")
def list_dead_letter(
    db: Annotated[Session, Depends(get_db)],
    job_type: Annotated[str | None, Query(max_length=100)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
) -> JobPage:
    rows, next_cursor = queries.list_jobs(
        db, statuses=[JobStatus.DEAD], job_type=job_type, limit=limit, cursor=cursor
    )
    return JobPage(items=[JobSummary.model_validate(r) for r in rows], next_cursor=next_cursor)


@router.post("/retry", response_model=RetryResult, summary="Retry dead-lettered jobs in bulk")
def retry_dead_letter(
    db: Annotated[Session, Depends(get_db)],
    rds: Annotated[redis.Redis, Depends(get_redis)],
    job_type: Annotated[str | None, Query(max_length=100, description="Only this job type")] = None,
    include_failed: Annotated[
        bool, Query(description="Also retry FAILED (non-retryable) jobs, e.g. after fixing a bug")
    ] = False,
    limit: Annotated[int, Query(ge=1, le=1000)] = 1000,
    body: Annotated[RetryRequest | None, Body()] = None,
) -> RetryResult:
    ids = retry_many(
        db,
        extra_attempts=(body or RetryRequest()).extra_attempts,
        job_type=job_type,
        include_failed=include_failed,
        max_jobs=limit,
    )
    db.commit()
    notify_jobs_available(rds, len(ids))
    return RetryResult(retried=len(ids), job_ids=ids)
