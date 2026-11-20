"""Manual retry of FAILED / DEAD jobs (the dead-letter queue's "fix and replay").

A human (or the dashboard) decides the underlying problem is fixed, so the
job goes back to QUEUED with a fresh budget: max_attempts = attempts + N.
The attempt counter is NOT reset; attempt numbers stay unique, and the
history of earlier failures is kept for the post-mortem.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.errors import ConflictError, NotFoundError
from app.models import MAX_ATTEMPTS_LIMIT, Job, JobStatus

RETRYABLE_STATUSES = (JobStatus.FAILED, JobStatus.DEAD)

_RETRY_SQL = text(
    """
    WITH target AS (
        SELECT id, status
          FROM jobs
         WHERE status = ANY(CAST(:statuses AS job_status[]))
           AND (CAST(:job_id AS uuid) IS NULL OR id = CAST(:job_id AS uuid))
           AND (CAST(:job_type AS text) IS NULL OR job_type = CAST(:job_type AS text))
           AND attempts < :limit_cap
         ORDER BY dead_lettered_at NULLS LAST, finished_at, id
         LIMIT :max_jobs
           FOR UPDATE SKIP LOCKED
    ),
    requeued AS (
        UPDATE jobs AS j
           SET status           = 'QUEUED',
               max_attempts     = LEAST(j.attempts + :extra_attempts, :limit_cap),
               run_at           = now(),
               result           = NULL,
               finished_at      = NULL,
               duration_ms      = NULL,
               dead_lettered_at = NULL
          FROM target AS t
         WHERE j.id = t.id
     RETURNING j.id, t.status AS previous
    ),
    events AS (
        INSERT INTO job_events (job_id, from_status, to_status, message)
        SELECT id, previous, 'QUEUED'::job_status,
               'manual retry: +' || CAST(:extra_attempts AS text) || ' attempts'
          FROM requeued
    )
    SELECT id FROM requeued
    """
)


def _requeue(
    session: Session,
    *,
    statuses: Sequence[JobStatus],
    extra_attempts: int,
    job_id: uuid.UUID | None = None,
    job_type: str | None = None,
    max_jobs: int = 1,
) -> list[uuid.UUID]:
    rows = session.execute(
        _RETRY_SQL,
        {
            "statuses": [s.value for s in statuses],
            "job_id": job_id,
            "job_type": job_type,
            "extra_attempts": extra_attempts,
            "limit_cap": MAX_ATTEMPTS_LIMIT,
            "max_jobs": max_jobs,
        },
    ).scalars()
    return list(rows)


def retry_job(session: Session, job_id: uuid.UUID, extra_attempts: int) -> None:
    """Requeue one FAILED/DEAD job. Raises NotFound / Conflict otherwise."""
    if _requeue(session, statuses=RETRYABLE_STATUSES, extra_attempts=extra_attempts, job_id=job_id):
        return
    job = session.scalar(select(Job).where(Job.id == job_id))
    if job is None:
        raise NotFoundError(f"job {job_id} not found")
    if job.status not in RETRYABLE_STATUSES:
        raise ConflictError(
            f"job is {job.status.value}; only FAILED or DEAD jobs can be retried",
            details={"status": job.status.value},
        )
    raise ConflictError("job has reached the attempt limit or is being retried by another request")


def retry_many(
    session: Session,
    *,
    extra_attempts: int,
    job_type: str | None = None,
    include_failed: bool = False,
    max_jobs: int = 1000,
) -> list[uuid.UUID]:
    """Requeue dead-lettered jobs in bulk (optionally FAILED ones too)."""
    statuses = RETRYABLE_STATUSES if include_failed else (JobStatus.DEAD,)
    return _requeue(
        session, statuses=statuses, extra_attempts=extra_attempts, job_type=job_type, max_jobs=max_jobs
    )
