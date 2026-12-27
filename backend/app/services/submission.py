"""Job submission: turn a validated request into a durable job row.

Idempotency
-----------
A client that times out cannot know whether its request arrived, so it
retries. With an `Idempotency-Key`, those retries are safe:

  first request with key K               -> job created            (201)
  repeat with key K and the same content -> the same job returned  (200, replay)
  repeat with key K but different content-> 409 Conflict (client bug)

"Same content" is decided by a SHA-256 fingerprint of the request. The unique
constraint on jobs.idempotency_key plus INSERT ... ON CONFLICT DO NOTHING
makes this race-free: if 20 identical requests arrive at the same instant,
PostgreSQL lets exactly one insert win and the others see that row.

Keys are kept for the life of the job row (no expiry window), which is the
simplest correct choice at this scale.
"""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from dataclasses import dataclass
from datetime import UTC

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.config import Settings
from app.errors import ConflictError, UnknownJobTypeError
from app.handlers import get_handler, registered_job_types
from app.models import Job, JobEvent, JobStatus
from app.schemas import JobCreate

log = logging.getLogger("queuepilot.submission")


@dataclass(frozen=True)
class SubmitResult:
    job: Job
    created: bool  # False -> an idempotent replay of an earlier submission


def request_fingerprint(req: JobCreate) -> str:
    """Stable hash of what the client asked for (not of server-chosen defaults).

    Key order in the payload doesn't matter, and the same instant written with
    different UTC offsets ("10:00+00:00" vs "12:00+02:00") hashes the same.
    """
    canonical = {
        "job_type": req.job_type,
        "payload": req.payload,
        "priority": req.priority,
        "run_at": req.run_at.astimezone(UTC).isoformat() if req.run_at else None,
        "max_attempts": req.max_attempts,
        "timeout_seconds": req.timeout_seconds,
    }
    # Added only when set, so fingerprints stored before assignment existed still match.
    if req.role:
        canonical["role"] = req.role
    if req.assigned_worker:
        canonical["assigned_worker"] = req.assigned_worker
    blob = json.dumps(canonical, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(blob.encode()).hexdigest()


def submit_job(
    session: Session, req: JobCreate, settings: Settings, idempotency_key: str | None = None
) -> SubmitResult:
    """Insert the job and its first timeline event in the caller's transaction.

    The caller commits, and only *then* signals workers (see signals.py), so a
    worker can never be woken for a job that might still roll back.
    """
    if get_handler(req.job_type) is None:
        raise UnknownJobTypeError(
            f"unknown job_type {req.job_type!r}",
            details={"registered_job_types": registered_job_types()},
        )

    fingerprint = request_fingerprint(req)

    # The database clock is the only clock (worker/API clocks may drift).
    db_now = session.scalar(select(func.now()))
    assert db_now is not None
    run_at = req.run_at or db_now
    status = JobStatus.PENDING if run_at > db_now else JobStatus.QUEUED

    stmt = (
        insert(Job)
        .values(
            id=uuid.uuid4(),
            job_type=req.job_type,
            payload=req.payload,
            priority=req.priority,
            status=status,
            run_at=run_at,
            max_attempts=req.max_attempts or settings.default_max_attempts,
            timeout_seconds=req.timeout_seconds or settings.default_timeout_seconds,
            role=req.role,
            assigned_worker=req.assigned_worker,
            idempotency_key=idempotency_key,
            payload_hash=fingerprint,
        )
        .on_conflict_do_nothing(index_elements=[Job.idempotency_key])
        .returning(Job.id)
    )
    new_id = session.execute(stmt).scalar_one_or_none()

    if new_id is None:
        # The key already exists (possibly inserted a moment ago by a
        # concurrent request, whose commit we waited for).
        existing = session.scalar(select(Job).where(Job.idempotency_key == idempotency_key))
        if existing is None:  # pragma: no cover - row vanished between statements
            raise ConflictError("idempotency key is in use by a request still in progress; retry")
        if existing.payload_hash != fingerprint:
            raise ConflictError(
                "Idempotency-Key was already used with a different request",
                details={"existing_job_id": str(existing.id)},
            )
        log.info("idempotent replay", extra={"job_id": str(existing.id), "idempotency_key": idempotency_key})
        return SubmitResult(job=existing, created=False)

    message = "submitted" if status is JobStatus.QUEUED else f"scheduled for {run_at.isoformat()}"
    session.add(JobEvent(job_id=new_id, from_status=None, to_status=status, message=message))
    session.flush()
    job = session.get(Job, new_id)
    assert job is not None

    log.info(
        "job submitted",
        extra={"job_id": str(new_id), "job_type": req.job_type, "status": status.value,
               "idempotency_key": idempotency_key},
    )
    return SubmitResult(job=job, created=True)
