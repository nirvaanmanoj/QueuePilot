"""Job endpoints: submit (idempotent), get one, list, manual retry."""

from __future__ import annotations

import uuid
from typing import Annotated

import redis
from fastapi import APIRouter, Body, Depends, Header, Query, Response, status
from sqlalchemy.orm import Session

from app import metrics
from app.config import Settings, get_settings
from app.db import get_db, get_redis
from app.errors import NotFoundError
from app.models import JobStatus
from app.queue.signals import notify_jobs_available
from app.schemas import (
    IDEMPOTENCY_KEY_PATTERN,
    AssignRequest,
    ErrorResponse,
    JobCreate,
    JobDetail,
    JobPage,
    JobSummary,
    RetryRequest,
)
from app.services import queries
from app.services.assignment import assign_job
from app.services.retry import retry_job
from app.services.submission import submit_job

router = APIRouter(prefix="/jobs", tags=["jobs"])

DbSession = Annotated[Session, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]
RedisClient = Annotated[redis.Redis, Depends(get_redis)]


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=JobDetail,
    responses={
        200: {"model": JobDetail, "description": "Idempotent replay: the job created earlier with this key"},
        409: {"model": ErrorResponse, "description": "Idempotency-Key reused with a different request"},
        422: {"model": ErrorResponse},
    },
    summary="Submit a background job",
)
def create_job(
    body: JobCreate,
    response: Response,
    db: DbSession,
    settings: AppSettings,
    rds: RedisClient,
    idempotency_key: Annotated[
        str | None,
        Header(
            alias="Idempotency-Key",
            pattern=IDEMPOTENCY_KEY_PATTERN,
            description="Retry-safe submission: repeats with the same key return the same job",
        ),
    ] = None,
) -> JobDetail:
    result = submit_job(db, body, settings, idempotency_key)
    db.commit()  # durable first ...
    if result.created and result.job.status is JobStatus.QUEUED:
        notify_jobs_available(rds)  # ... then wake workers (best effort)
    if result.created:
        metrics.JOBS_SUBMITTED.labels(result.job.job_type).inc()
    else:
        metrics.IDEMPOTENT_REPLAYS.inc()
        response.status_code = status.HTTP_200_OK
        response.headers["Idempotent-Replayed"] = "true"
    response.headers["Location"] = f"/jobs/{result.job.id}"
    return JobDetail.model_validate(queries.get_job(db, result.job.id))


@router.get(
    "/{job_id}",
    response_model=JobDetail,
    responses={404: {"model": ErrorResponse}},
    summary="Get one job with its attempt history and timeline",
)
def get_job(job_id: uuid.UUID, db: DbSession) -> JobDetail:
    job = queries.get_job(db, job_id)
    if job is None:
        raise NotFoundError(f"job {job_id} not found")
    return JobDetail.model_validate(job)


@router.get("", response_model=JobPage, summary="List jobs, newest first")
def list_jobs(
    db: DbSession,
    status_filter: Annotated[
        list[JobStatus] | None,
        Query(alias="status", description="Repeat to filter by several, e.g. ?status=FAILED&status=DEAD"),
    ] = None,
    job_type: Annotated[str | None, Query(max_length=100)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
) -> JobPage:
    rows, next_cursor = queries.list_jobs(
        db, statuses=status_filter, job_type=job_type, limit=limit, cursor=cursor
    )
    return JobPage(items=[JobSummary.model_validate(r) for r in rows], next_cursor=next_cursor)


@router.post(
    "/{job_id}/assign",
    response_model=JobDetail,
    responses={404: {"model": ErrorResponse}, 409: {"model": ErrorResponse}},
    summary="Change who may take a waiting job",
)
def assign(job_id: uuid.UUID, body: AssignRequest, db: DbSession, rds: RedisClient) -> JobDetail:
    assign_job(db, job_id, body)
    db.commit()
    notify_jobs_available(rds)
    return JobDetail.model_validate(queries.get_job(db, job_id))


@router.post(
    "/{job_id}/retry",
    response_model=JobDetail,
    responses={404: {"model": ErrorResponse}, 409: {"model": ErrorResponse}},
    summary="Manually retry a FAILED or DEAD job",
)
def retry(
    job_id: uuid.UUID,
    db: DbSession,
    rds: RedisClient,
    body: Annotated[RetryRequest | None, Body()] = None,
) -> JobDetail:
    retry_job(db, job_id, (body or RetryRequest()).extra_attempts)
    db.commit()
    notify_jobs_available(rds)
    return JobDetail.model_validate(queries.get_job(db, job_id))
