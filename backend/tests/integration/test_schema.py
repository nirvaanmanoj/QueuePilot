"""The database itself enforces QueuePilot's invariants.

Each test tries to write something impossible and checks PostgreSQL refuses.
"""

from __future__ import annotations

import time
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.exc import DataError, IntegrityError
from sqlalchemy.orm import Session

from app.models import AttemptOutcome, Job, JobAttempt, JobEvent, JobStatus

pytestmark = pytest.mark.integration


def _job(**overrides: object) -> Job:
    fields: dict[str, object] = {"job_type": "document.process", "payload": {"doc": 1}}
    fields.update(overrides)
    return Job(**fields)


# --- defaults -----------------------------------------------------------------

def test_new_job_gets_safe_defaults(db: Session) -> None:
    job = _job()
    db.add(job)
    db.commit()
    db.refresh(job)

    assert isinstance(job.id, uuid.UUID)
    assert job.status is JobStatus.PENDING
    assert job.priority == 5
    assert job.attempts == 0
    assert job.lease_token == 0
    assert job.lease_owner is None
    assert job.created_at is not None and job.run_at is not None


def test_database_generates_defaults_for_raw_sql_inserts(engine: Engine) -> None:
    with engine.begin() as conn:
        row = conn.execute(
            text("INSERT INTO jobs (job_type) VALUES ('x') RETURNING id, status, priority, payload")
        ).one()
    assert row.id is not None
    assert row.status == "PENDING"
    assert row.priority == 5
    assert row.payload == {}


# --- constraints --------------------------------------------------------------

def test_unknown_status_is_rejected(engine: Engine) -> None:
    with pytest.raises(DataError), engine.begin() as conn:
        conn.execute(text("INSERT INTO jobs (job_type, status) VALUES ('x', 'BOGUS')"))


@pytest.mark.parametrize(
    "overrides",
    [
        {"priority": 10},
        {"priority": -1},
        {"max_attempts": 0},
        {"timeout_seconds": 0},
        {"attempts": -1},
        {"job_type": ""},
    ],
)
def test_out_of_range_values_are_rejected(db: Session, overrides: dict[str, object]) -> None:
    db.add(_job(**overrides))
    with pytest.raises(IntegrityError, match="ck_jobs_"):
        db.commit()


def test_running_job_must_have_a_lease(db: Session) -> None:
    db.add(_job(status=JobStatus.RUNNING))  # no lease_owner / lease_expires_at
    with pytest.raises(IntegrityError, match="ck_jobs_running_has_lease"):
        db.commit()


def test_running_job_with_lease_is_accepted(db: Session) -> None:
    db.add(_job(
        status=JobStatus.RUNNING,
        lease_owner="worker-1",
        lease_expires_at=datetime.now(UTC) + timedelta(seconds=30),
        lease_token=1,
    ))
    db.commit()


def test_duplicate_idempotency_key_is_rejected(db: Session) -> None:
    db.add(_job(idempotency_key="order-42"))
    db.commit()
    db.add(_job(idempotency_key="order-42"))
    with pytest.raises(IntegrityError, match="uq_jobs_idempotency_key"):
        db.commit()


def test_many_jobs_without_idempotency_key_are_allowed(db: Session) -> None:
    db.add_all([_job(), _job(), _job()])
    db.commit()
    assert db.scalar(select(text("count(*)")).select_from(Job)) == 3


def test_attempt_numbers_are_unique_per_job(db: Session) -> None:
    job = _job()
    db.add(job)
    db.flush()
    db.add(JobAttempt(job_id=job.id, attempt_number=1, worker_id="w1", lease_token=1))
    db.add(JobAttempt(job_id=job.id, attempt_number=1, worker_id="w2", lease_token=2))
    with pytest.raises(IntegrityError, match="uq_job_attempts_job_attempt"):
        db.commit()


def test_deleting_a_job_deletes_its_history(db: Session) -> None:
    job = _job()
    db.add(job)
    db.flush()
    db.add(JobAttempt(job_id=job.id, attempt_number=1, worker_id="w1", lease_token=1,
                      outcome=AttemptOutcome.ERROR, error="boom"))
    db.add(JobEvent(job_id=job.id, from_status=None, to_status=JobStatus.PENDING))
    db.commit()

    db.execute(text("DELETE FROM jobs WHERE id = :id"), {"id": job.id})
    db.commit()

    assert db.scalar(text("SELECT count(*) FROM job_attempts")) == 0
    assert db.scalar(text("SELECT count(*) FROM job_events")) == 0


# --- trigger ------------------------------------------------------------------

def test_updated_at_changes_even_for_raw_sql_updates(engine: Engine) -> None:
    with engine.begin() as conn:
        job_id, before = conn.execute(
            text("INSERT INTO jobs (job_type) VALUES ('x') RETURNING id, updated_at")
        ).one()
    time.sleep(0.05)  # now() is per-transaction; make sure the clock moves
    with engine.begin() as conn:
        after = conn.execute(
            text("UPDATE jobs SET status = 'QUEUED' WHERE id = :id RETURNING updated_at"),
            {"id": job_id},
        ).scalar_one()
    assert after > before


# --- idempotent upsert used by the demo handler ------------------------------

def test_processed_document_upsert_is_idempotent(engine: Engine) -> None:
    upsert = text(
        """
        INSERT INTO processed_documents (document_id, job_id, checksum, word_count)
        VALUES (:doc, :job, 'abc', 10)
        ON CONFLICT (document_id) DO UPDATE
           SET processing_count = processed_documents.processing_count + 1,
               last_processed_at = now()
        """
    )
    job_id = uuid.uuid4()
    for _ in range(3):  # simulate the same job being delivered three times
        with engine.begin() as conn:
            conn.execute(upsert, {"doc": "doc-1", "job": job_id})

    with engine.connect() as conn:
        rows = conn.execute(text("SELECT processing_count FROM processed_documents")).all()
    assert rows == [(3,)]  # one document, executed three times, no duplicates


# --- indexes ------------------------------------------------------------------

def test_claim_query_uses_the_partial_index(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text(
            "INSERT INTO jobs (job_type, status, priority) "
            "SELECT 'x', 'COMPLETED', 5 FROM generate_series(1, 2000)"
        ))
        conn.execute(text("INSERT INTO jobs (job_type, status) VALUES ('x', 'QUEUED')"))
        conn.execute(text("ANALYZE jobs"))
        plan = "\n".join(
            r[0] for r in conn.execute(text(
                "EXPLAIN SELECT id FROM jobs WHERE status = 'QUEUED' AND run_at <= now() "
                "ORDER BY priority DESC, run_at LIMIT 10 FOR UPDATE SKIP LOCKED"
            ))
        )
    assert "ix_jobs_claimable" in plan, plan
