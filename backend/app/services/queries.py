"""Read-side queries: job details, listing with keyset pagination, stats."""

from __future__ import annotations

import base64
import binascii
import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import func, select, text, tuple_
from sqlalchemy.orm import Session, selectinload

from app.errors import BadRequestError
from app.models import AttemptOutcome, Job, JobStatus


def get_job(session: Session, job_id: uuid.UUID) -> Job | None:
    stmt = (
        select(Job)
        .where(Job.id == job_id)
        .options(selectinload(Job.attempt_history), selectinload(Job.events))
    )
    return session.scalar(stmt)


# --- cursor pagination ----------------------------------------------------------
# Offset pagination ("page 3") skips or repeats rows when new jobs arrive while
# you page. Keyset pagination remembers the last row seen (created_at, id) and
# asks for rows strictly after it, which stays correct under concurrent inserts.

def encode_cursor(created_at: datetime, job_id: uuid.UUID) -> str:
    raw = f"{created_at.isoformat()}|{job_id}".encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        created_raw, id_raw = base64.urlsafe_b64decode(padded).decode().split("|")
        return datetime.fromisoformat(created_raw), uuid.UUID(id_raw)
    except (ValueError, binascii.Error, UnicodeDecodeError) as exc:
        raise BadRequestError("invalid cursor") from exc


def list_jobs(
    session: Session,
    *,
    statuses: Sequence[JobStatus] | None = None,
    job_type: str | None = None,
    limit: int = 50,
    cursor: str | None = None,
) -> tuple[list[Job], str | None]:
    stmt = select(Job)
    if statuses:
        stmt = stmt.where(Job.status.in_(statuses))
    if job_type:
        stmt = stmt.where(Job.job_type == job_type)
    if cursor:
        c_created, c_id = decode_cursor(cursor)
        stmt = stmt.where(tuple_(Job.created_at, Job.id) < tuple_(c_created, c_id))

    # Fetch one extra row to know whether another page exists.
    stmt = stmt.order_by(Job.created_at.desc(), Job.id.desc()).limit(limit + 1)
    rows = list(session.scalars(stmt))

    next_cursor = None
    if len(rows) > limit:
        rows = rows[:limit]
        last = rows[-1]
        next_cursor = encode_cursor(last.created_at, last.id)
    return rows, next_cursor


def duration_stats(session: Session) -> tuple[float | None, float | None]:
    """(mean, p95) execution time in ms over completed jobs."""
    row = session.execute(text(
        "SELECT avg(duration_ms), percentile_cont(0.95) WITHIN GROUP (ORDER BY duration_ms) "
        "FROM jobs WHERE status = 'COMPLETED' AND duration_ms IS NOT NULL"
    )).one()
    return (float(row[0]) if row[0] is not None else None,
            float(row[1]) if row[1] is not None else None)


def completed_since(session: Session, seconds: int) -> int:
    return int(session.execute(text(
        "SELECT count(*) FROM jobs WHERE status = 'COMPLETED' "
        "AND finished_at > now() - make_interval(secs => :s)"
    ), {"s": seconds}).scalar_one())


def retry_stats(session: Session) -> tuple[int, int, dict[AttemptOutcome, int]]:
    jobs_with_retries, total_retries = session.execute(text(
        "SELECT count(*) FILTER (WHERE attempts > 1), "
        "       coalesce(sum(attempts - 1) FILTER (WHERE attempts > 1), 0) FROM jobs"
    )).one()
    by_outcome = {o: 0 for o in AttemptOutcome}
    for outcome, n in session.execute(text(
        "SELECT outcome, count(*) FROM job_attempts WHERE outcome IS NOT NULL GROUP BY outcome"
    )):
        by_outcome[AttemptOutcome(outcome)] = n
    return int(jobs_with_retries), int(total_retries), by_outcome


def recent_events(session: Session, limit: int) -> list[Any]:
    return list(session.execute(text(
        "SELECT e.id, e.job_id, j.job_type, e.from_status, e.to_status, e.message, e.created_at "
        "FROM job_events e JOIN jobs j ON j.id = e.job_id "
        "ORDER BY e.id DESC LIMIT :limit"
    ), {"limit": limit}).mappings())


def status_counts(session: Session) -> dict[JobStatus, int]:
    counts = {s: 0 for s in JobStatus}
    for status, n in session.execute(select(Job.status, func.count()).group_by(Job.status)):
        counts[status] = n
    return counts
