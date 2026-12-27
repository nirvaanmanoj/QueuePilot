"""Atomic job claiming and lease-guarded (fenced) completion.

These are the most important statements in the system, so they are written
as explicit SQL rather than hidden behind the ORM.

CLAIM
  One statement picks up to N due QUEUED jobs with FOR UPDATE SKIP LOCKED,
  marks them RUNNING with a lease, bumps the fencing token, and records the
  attempt and the timeline event. Rows locked by another worker's claim are
  skipped, so two workers can never claim the same job. Because it is one
  statement it is also one transaction: either all of it happens or none.

FINISH
  Every write after the claim says "... WHERE id = :id AND status = 'RUNNING'
  AND lease_token = :token". If the job has since been re-claimed by someone
  else (token moved on) or recovered, the update matches 0 rows and the stale
  worker's result is discarded. That is fencing.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models import AttemptOutcome, JobStatus

MAX_ERROR_LENGTH = 4000


@dataclass(frozen=True)
class ClaimedJob:
    id: uuid.UUID
    job_type: str
    payload: dict[str, Any]
    attempt: int
    max_attempts: int
    lease_token: int
    timeout_seconds: int


_CLAIM_SQL = text(
    """
    WITH picked AS (
        SELECT id
          FROM jobs
         WHERE status = 'QUEUED' AND run_at <= now()
           -- routing: only tasks open to anyone, to this worker, or to its roles
           AND (assigned_worker IS NULL OR assigned_worker = :worker_id)
           AND (role IS NULL OR CAST(:roles AS text[]) IS NULL OR role = ANY(CAST(:roles AS text[])))
         ORDER BY priority DESC, run_at
         LIMIT :limit
           FOR UPDATE SKIP LOCKED
    ),
    claimed AS (
        UPDATE jobs AS j
           SET status           = 'RUNNING',
               lease_owner      = :worker_id,
               lease_expires_at = now() + make_interval(secs => CAST(:lease_seconds AS double precision)),
               lease_token      = j.lease_token + 1,
               attempts         = j.attempts + 1,
               started_at       = now(),
               finished_at      = NULL,
               duration_ms      = NULL
          FROM picked
         WHERE j.id = picked.id
     RETURNING j.id, j.job_type, j.payload, j.attempts, j.max_attempts,
               j.lease_token, j.timeout_seconds, j.priority, j.run_at
    ),
    new_attempts AS (
        INSERT INTO job_attempts (job_id, attempt_number, worker_id, lease_token)
        SELECT id, attempts, :worker_id, lease_token FROM claimed
    ),
    new_events AS (
        INSERT INTO job_events (job_id, from_status, to_status, message)
        SELECT id, 'QUEUED'::job_status, 'RUNNING'::job_status,
               'attempt ' || attempts || ' claimed by ' || CAST(:worker_id AS text)
          FROM claimed
    )
    SELECT * FROM claimed ORDER BY priority DESC, run_at
    """
)


def claim_jobs(
    session: Session, worker_id: str, limit: int, lease_seconds: float,
    roles: Sequence[str] | None = None,
) -> list[ClaimedJob]:
    """Atomically claim up to `limit` due jobs `worker_id` may take. Caller commits.

    `roles=None` means the worker covers every role.
    """
    if limit <= 0:
        return []
    rows = session.execute(
        _CLAIM_SQL,
        {"worker_id": worker_id, "limit": limit, "lease_seconds": lease_seconds,
         "roles": list(roles) if roles is not None else None},
    ).all()
    return [
        ClaimedJob(
            id=r.id, job_type=r.job_type, payload=r.payload, attempt=r.attempts,
            max_attempts=r.max_attempts, lease_token=r.lease_token,
            timeout_seconds=r.timeout_seconds,
        )
        for r in rows
    ]


_FINISH_SQL = text(
    """
    WITH finished AS (
        UPDATE jobs
           SET status           = CAST(:status AS job_status),
               result           = CAST(:result AS jsonb),
               last_error       = :error,
               finished_at      = CASE WHEN :terminal THEN now() END,
               duration_ms      = CASE WHEN :terminal
                                       THEN (EXTRACT(EPOCH FROM now() - started_at) * 1000)::int END,
               dead_lettered_at = CASE WHEN CAST(:status AS job_status) = 'DEAD' THEN now() END,
               lease_owner      = NULL,
               lease_expires_at = NULL
         WHERE id = :job_id
           AND status = 'RUNNING'
           AND lease_token = :lease_token          -- fencing: only the current owner
     RETURNING id, attempts
    ),
    closed_attempt AS (
        UPDATE job_attempts AS a
           SET finished_at = now(),
               outcome     = CAST(:outcome AS attempt_outcome),
               error       = :error,
               duration_ms = (EXTRACT(EPOCH FROM now() - a.started_at) * 1000)::int
          FROM finished
         WHERE a.job_id = finished.id AND a.attempt_number = finished.attempts
    ),
    event AS (
        INSERT INTO job_events (job_id, from_status, to_status, message)
        SELECT id, 'RUNNING'::job_status, CAST(:status AS job_status), :message FROM finished
    )
    SELECT count(*) FROM finished
    """
)


def _finish(
    session: Session,
    *,
    job_id: uuid.UUID,
    lease_token: int,
    status: JobStatus,
    outcome: AttemptOutcome,
    terminal: bool,
    result: dict[str, Any] | None = None,
    error: str | None = None,
    message: str | None = None,
) -> bool:
    """Apply a RUNNING -> `status` transition. Returns False if the lease was lost."""
    if error is not None:
        error = error[:MAX_ERROR_LENGTH]
    if message is not None:
        message = message[:MAX_ERROR_LENGTH]
    updated = session.execute(
        _FINISH_SQL,
        {
            "job_id": job_id,
            "lease_token": lease_token,
            "status": status.value,
            "outcome": outcome.value,
            "terminal": terminal,
            "result": json.dumps(result) if result is not None else None,
            "error": error,
            "message": message,
        },
    ).scalar_one()
    return updated == 1


def complete_job(
    session: Session, job_id: uuid.UUID, lease_token: int, result: dict[str, Any]
) -> bool:
    return _finish(
        session, job_id=job_id, lease_token=lease_token, status=JobStatus.COMPLETED,
        outcome=AttemptOutcome.SUCCEEDED, terminal=True, result=result,
    )


_FAIL_SQL = text(
    """
    WITH target AS (
        SELECT id, attempts,
               CASE WHEN :permanent                THEN 'FAILED'
                    WHEN attempts >= max_attempts  THEN 'DEAD'
                    ELSE                                'RETRYING'
               END::job_status AS next_status
          FROM jobs
         WHERE id = :job_id
           AND status = 'RUNNING'
           AND lease_token = :lease_token          -- fencing: only the current owner
           FOR UPDATE
    ),
    updated AS (
        UPDATE jobs AS j
           SET status           = t.next_status,
               last_error       = :error,
               run_at           = CASE WHEN t.next_status = 'RETRYING'
                                       THEN now() + make_interval(secs => CAST(:retry_delay AS double precision))
                                       ELSE j.run_at END,
               finished_at      = CASE WHEN t.next_status <> 'RETRYING' THEN now() END,
               duration_ms      = CASE WHEN t.next_status <> 'RETRYING'
                                       THEN (EXTRACT(EPOCH FROM now() - j.started_at) * 1000)::int END,
               dead_lettered_at = CASE WHEN t.next_status = 'DEAD' THEN now() END,
               lease_owner      = NULL,
               lease_expires_at = NULL
          FROM target AS t
         WHERE j.id = t.id
     RETURNING j.id, j.attempts, j.status, j.run_at
    ),
    closed_attempt AS (
        UPDATE job_attempts AS a
           SET finished_at = now(),
               outcome     = CAST(:outcome AS attempt_outcome),
               error       = :error,
               duration_ms = (EXTRACT(EPOCH FROM now() - a.started_at) * 1000)::int
          FROM updated AS u
         WHERE a.job_id = u.id AND a.attempt_number = u.attempts
    ),
    event AS (
        INSERT INTO job_events (job_id, from_status, to_status, message)
        SELECT u.id, 'RUNNING'::job_status, u.status,
               'attempt ' || u.attempts || ' ' || lower(CAST(:outcome AS text)) ||
               CASE u.status
                   WHEN 'RETRYING' THEN '; retrying in ' || round(CAST(:retry_delay AS numeric), 1) || 's'
                   WHEN 'DEAD'     THEN '; retries exhausted, moved to dead-letter queue'
                   ELSE                 '; non-retryable error, not retried'
               END
          FROM updated AS u
    )
    SELECT status, run_at FROM updated
    """
)


def fail_attempt(
    session: Session,
    job_id: uuid.UUID,
    lease_token: int,
    error: str,
    *,
    outcome: AttemptOutcome = AttemptOutcome.ERROR,
    permanent: bool = False,
    retry_delay: float = 0.0,
) -> JobStatus | None:
    """Record a failed attempt and decide what happens next, atomically:

      permanent error             -> FAILED   (retrying cannot help)
      attempts >= max_attempts    -> DEAD     (dead-letter queue)
      otherwise                   -> RETRYING (run again after `retry_delay`)

    Returns the new status, or None if the lease was lost (nothing changed).
    """
    row = session.execute(
        _FAIL_SQL,
        {
            "job_id": job_id,
            "lease_token": lease_token,
            "error": error[:MAX_ERROR_LENGTH],
            "outcome": outcome.value,
            "permanent": permanent,
            "retry_delay": max(retry_delay, 0.0),
        },
    ).first()
    return JobStatus(row.status) if row else None


_RENEW_SQL = text(
    """
    UPDATE jobs AS j
       SET lease_expires_at = now() + make_interval(secs => CAST(:lease_seconds AS double precision))
      FROM unnest(CAST(:ids AS uuid[]), CAST(:tokens AS bigint[])) AS mine(id, token)
     WHERE j.id = mine.id
       AND j.lease_token = mine.token             -- still ours?
       AND j.status = 'RUNNING'
       AND j.lease_owner = :worker_id
    RETURNING j.id
    """
)


def renew_leases(
    session: Session, worker_id: str, held: list[tuple[uuid.UUID, int]], lease_seconds: float
) -> set[uuid.UUID]:
    """Extend the leases this worker still owns. Returns the ids still owned;
    any job missing from the result was taken away (expired and recovered)."""
    if not held:
        return set()
    ids = [job_id for job_id, _ in held]
    tokens = [token for _, token in held]
    rows = session.execute(
        _RENEW_SQL,
        {"ids": ids, "tokens": tokens, "worker_id": worker_id, "lease_seconds": lease_seconds},
    ).scalars()
    return set(rows)


_EXPIRED_SQL = text(
    """
    SELECT id, attempts, lease_token, lease_owner
      FROM jobs
     WHERE status = 'RUNNING' AND lease_expires_at < now()
     ORDER BY lease_expires_at
     LIMIT :limit
       FOR UPDATE SKIP LOCKED
    """
)


@dataclass(frozen=True)
class ExpiredLease:
    id: uuid.UUID
    attempt: int
    lease_token: int
    lease_owner: str | None


def lock_expired_leases(session: Session, limit: int) -> list[ExpiredLease]:
    """Lock up to `limit` RUNNING jobs whose lease has expired (for the reaper).

    The rows stay locked until the caller's transaction ends, so a worker that
    tries to renew at the same moment waits, then sees it no longer owns them.
    """
    return [
        ExpiredLease(id=r.id, attempt=r.attempts, lease_token=r.lease_token, lease_owner=r.lease_owner)
        for r in session.execute(_EXPIRED_SQL, {"limit": limit})
    ]


def release_job(session: Session, job_id: uuid.UUID, lease_token: int, reason: str) -> bool:
    """Give a job back to the queue (e.g. worker shutting down mid-job)."""
    return _finish(
        session, job_id=job_id, lease_token=lease_token, status=JobStatus.QUEUED,
        outcome=AttemptOutcome.CANCELLED, terminal=False, error=reason, message=reason,
    )
