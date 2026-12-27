"""Change who may take a job that is still waiting."""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.errors import ConflictError, NotFoundError
from app.models import Job, JobEvent, JobStatus
from app.roles import ROLE_LABELS
from app.schemas import AssignRequest

WAITING = (JobStatus.PENDING, JobStatus.QUEUED, JobStatus.RETRYING)


def assign_job(session: Session, job_id: uuid.UUID, req: AssignRequest) -> None:
    # The row lock keeps a worker from claiming it halfway through the change.
    job = session.scalar(select(Job).where(Job.id == job_id).with_for_update())
    if job is None:
        raise NotFoundError(f"job {job_id} not found")
    if job.status not in WAITING:
        raise ConflictError(
            f"job is {job.status.value}; only waiting jobs can be reassigned",
            details={"status": job.status.value},
        )
    job.role, job.assigned_worker = req.role, req.assigned_worker
    who = req.assigned_worker or (ROLE_LABELS[req.role] if req.role else "anyone")
    session.add(JobEvent(job_id=job.id, from_status=job.status, to_status=job.status,
                         message=f"assigned to {who}"))
