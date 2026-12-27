"""Database tables (SQLAlchemy 2.0 typed models).

PostgreSQL is the source of truth for every job. Several invariants are
enforced *by the database itself* (CHECK / UNIQUE constraints), so a bug in
Python code cannot silently write an impossible state.
"""

from __future__ import annotations

import enum
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    SmallInteger,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

# Predictable constraint names make migrations reviewable and reversible.
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class JobStatus(str, enum.Enum):
    PENDING = "PENDING"      # accepted; waiting for run_at (scheduled/delayed)
    QUEUED = "QUEUED"        # due now; a worker may claim it
    RUNNING = "RUNNING"      # claimed; a worker holds a valid lease
    COMPLETED = "COMPLETED"  # finished successfully (terminal)
    FAILED = "FAILED"        # non-retryable error, e.g. invalid payload (terminal)
    RETRYING = "RETRYING"    # an attempt failed; waiting for backoff to pass
    DEAD = "DEAD"            # retries exhausted -> dead-letter queue (terminal)


TERMINAL_STATUSES = frozenset({JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.DEAD})


class AttemptOutcome(str, enum.Enum):
    SUCCEEDED = "SUCCEEDED"
    ERROR = "ERROR"                  # handler raised
    TIMEOUT = "TIMEOUT"              # exceeded timeout_seconds, killed
    LEASE_EXPIRED = "LEASE_EXPIRED"  # worker vanished; recovered by the reaper
    CANCELLED = "CANCELLED"          # worker shut down before finishing


def _pg_enum(enum_cls: type[enum.Enum], name: str) -> Enum:
    return Enum(enum_cls, name=name, values_callable=lambda e: [m.value for m in e])


job_status_enum = _pg_enum(JobStatus, "job_status")
attempt_outcome_enum = _pg_enum(AttemptOutcome, "attempt_outcome")

PRIORITY_MIN, PRIORITY_MAX, PRIORITY_DEFAULT = 0, 9, 5
# Hard ceiling (manual retries add attempts); the API caps new jobs at 50.
MAX_ATTEMPTS_LIMIT = 1000


class Job(Base):
    __tablename__ = "jobs"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    job_type: Mapped[str] = mapped_column(Text, nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    priority: Mapped[int] = mapped_column(
        SmallInteger, nullable=False, default=PRIORITY_DEFAULT,
        server_default=text(str(PRIORITY_DEFAULT)),
    )
    status: Mapped[JobStatus] = mapped_column(
        job_status_enum, nullable=False, default=JobStatus.PENDING,
        server_default=JobStatus.PENDING.value,
    )

    # Who may take it: a role, one named worker, or (both NULL) anyone.
    role: Mapped[str | None] = mapped_column(Text)
    assigned_worker: Mapped[str | None] = mapped_column(Text)

    # Idempotency: same key => same logical job. NULL keys are allowed many times.
    idempotency_key: Mapped[str | None] = mapped_column(Text, unique=True)
    payload_hash: Mapped[str | None] = mapped_column(Text)

    # Retry bookkeeping
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=5, server_default="5")
    timeout_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=60, server_default="60")
    run_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    # Lease (ownership). lease_token is the fencing token: +1 on every claim.
    lease_owner: Mapped[str | None] = mapped_column(Text)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_token: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")

    # Outcome
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    last_error: Mapped[str | None] = mapped_column(Text)

    # Timestamps
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    dead_lettered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    @property
    def subject(self) -> str | None:
        """What the job is about, for lists: a web address, a name, the first words."""
        for key in ("url", "document_id", "text", "rows", "first", "names", "message"):
            value = self.payload.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip().splitlines()[0][:80]
        return None

    attempt_history: Mapped[list[JobAttempt]] = relationship(
        back_populates="job", cascade="all, delete-orphan", passive_deletes=True,
        order_by="JobAttempt.attempt_number",
    )
    events: Mapped[list[JobEvent]] = relationship(
        back_populates="job", cascade="all, delete-orphan", passive_deletes=True,
        order_by="JobEvent.id",
    )

    __table_args__ = (
        CheckConstraint(
            f"priority BETWEEN {PRIORITY_MIN} AND {PRIORITY_MAX}", name="priority_range"
        ),
        CheckConstraint("attempts >= 0", name="attempts_non_negative"),
        CheckConstraint(f"max_attempts BETWEEN 1 AND {MAX_ATTEMPTS_LIMIT}", name="max_attempts_range"),
        CheckConstraint("timeout_seconds > 0", name="timeout_positive"),
        CheckConstraint("role IS NULL OR assigned_worker IS NULL", name="single_assignment"),
        CheckConstraint("length(job_type) BETWEEN 1 AND 100", name="job_type_length"),
        # A RUNNING job must always have an owner and an expiry.
        CheckConstraint(
            "status <> 'RUNNING' OR (lease_owner IS NOT NULL AND lease_expires_at IS NOT NULL)",
            name="running_has_lease",
        ),
        # Claim query: "highest priority, oldest first, among QUEUED jobs".
        Index(
            "ix_jobs_claimable", text("priority DESC"), "run_at",
            postgresql_where=text("status = 'QUEUED'"),
        ),
        # Dispatcher: "which PENDING/RETRYING jobs are now due?"
        Index(
            "ix_jobs_due", "run_at",
            postgresql_where=text("status IN ('PENDING', 'RETRYING')"),
        ),
        # Reaper: "which leases have expired?"
        Index(
            "ix_jobs_lease_expiry", "lease_expires_at",
            postgresql_where=text("status = 'RUNNING'"),
        ),
        # Dashboard listing/filtering.
        Index("ix_jobs_status_created", "status", text("created_at DESC")),
    )


class JobAttempt(Base):
    """One row per execution attempt -> the job's retry history."""

    __tablename__ = "job_attempts"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    job_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False
    )
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False)
    worker_id: Mapped[str] = mapped_column(Text, nullable=False)
    lease_token: Mapped[int] = mapped_column(BigInteger, nullable=False)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    outcome: Mapped[AttemptOutcome | None] = mapped_column(attempt_outcome_enum)  # NULL = in progress
    error: Mapped[str | None] = mapped_column(Text)
    duration_ms: Mapped[int | None] = mapped_column(Integer)

    job: Mapped[Job] = relationship(back_populates="attempt_history")

    __table_args__ = (
        UniqueConstraint("job_id", "attempt_number", name="uq_job_attempts_job_attempt"),
        CheckConstraint("attempt_number >= 1", name="attempt_number_positive"),
        Index("ix_job_attempts_job_id", "job_id"),
    )


class JobEvent(Base):
    """Append-only timeline of status changes (feeds 'recent activity')."""

    __tablename__ = "job_events"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    job_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False
    )
    from_status: Mapped[JobStatus | None] = mapped_column(job_status_enum)
    to_status: Mapped[JobStatus] = mapped_column(job_status_enum, nullable=False)
    message: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    job: Mapped[Job] = relationship(back_populates="events")

    __table_args__ = (
        Index("ix_job_events_job_id", "job_id"),
        Index("ix_job_events_created", text("created_at DESC")),
    )


class ProcessedDocument(Base):
    """Output of the demo document handler.

    The primary key on document_id is what makes the handler idempotent:
    re-running the same job upserts this row instead of creating a duplicate,
    and `processing_count` shows how many times it actually executed.
    """

    __tablename__ = "processed_documents"

    document_id: Mapped[str] = mapped_column(Text, primary_key=True)
    job_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    checksum: Mapped[str] = mapped_column(Text, nullable=False)
    word_count: Mapped[int] = mapped_column(Integer, nullable=False)
    processing_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    first_processed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    last_processed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
