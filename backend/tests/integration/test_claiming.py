"""Atomic claiming and fenced completion against real PostgreSQL."""

from __future__ import annotations

import threading
import uuid
from collections import Counter

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.models import JobStatus
from app.queue.claiming import claim_jobs, complete_job, fail_attempt, release_job, renew_leases
from tests.integration.conftest import insert_jobs, job_row

pytestmark = pytest.mark.integration


def _claim(engine: Engine, worker: str = "w1", limit: int = 1, lease: float = 30):
    with Session(engine) as s, s.begin():
        return claim_jobs(s, worker, limit, lease)


def _events(engine: Engine, job_id: uuid.UUID) -> list[tuple[str | None, str]]:
    with engine.connect() as conn:
        return [tuple(r) for r in conn.execute(
            text("SELECT from_status, to_status FROM job_events WHERE job_id = :id ORDER BY id"),
            {"id": job_id},
        )]


def _attempts(engine: Engine, job_id: uuid.UUID) -> list[tuple]:
    with engine.connect() as conn:
        return [tuple(r) for r in conn.execute(
            text("SELECT attempt_number, worker_id, lease_token, outcome, error "
                 "FROM job_attempts WHERE job_id = :id ORDER BY attempt_number"),
            {"id": job_id},
        )]


# --- claim --------------------------------------------------------------------------

def test_claim_sets_lease_bumps_token_and_records_attempt(engine: Engine) -> None:
    [job_id] = insert_jobs(engine, 1, payload={"k": "v"})

    [claimed] = _claim(engine, "worker-A", lease=30)

    assert claimed.id == job_id
    assert (claimed.attempt, claimed.lease_token, claimed.payload) == (1, 1, {"k": "v"})
    row = job_row(engine, job_id)
    assert row.status == "RUNNING"
    assert row.lease_owner == "worker-A"
    lease_len = (row.lease_expires_at - row.started_at).total_seconds()
    assert 29 <= lease_len <= 31
    assert _attempts(engine, job_id) == [(1, "worker-A", 1, None, None)]
    assert _events(engine, job_id)[-1] == ("QUEUED", "RUNNING")


def test_claim_respects_limit(engine: Engine) -> None:
    insert_jobs(engine, 10)
    assert len(_claim(engine, limit=3)) == 3
    assert len(_claim(engine, limit=100)) == 7
    assert _claim(engine, limit=5) == []


def test_highest_priority_first_then_oldest(engine: Engine) -> None:
    low = insert_jobs(engine, 2, priority=1)
    high = insert_jobs(engine, 2, priority=9)
    mid = insert_jobs(engine, 2, priority=5)

    order = [j.id for j in _claim(engine, limit=6)]

    assert order == high + mid + low


def test_only_due_queued_jobs_are_claimed(engine: Engine) -> None:
    insert_jobs(engine, 1, status="QUEUED", run_at_offset_seconds=3600)  # future
    insert_jobs(engine, 1, status="PENDING")
    insert_jobs(engine, 1, status="RETRYING")
    insert_jobs(engine, 1, status="COMPLETED")
    due = insert_jobs(engine, 1, status="QUEUED")

    assert [j.id for j in _claim(engine, limit=10)] == due


def test_concurrent_claimers_never_share_a_job(engine: Engine) -> None:
    """8 threads race over 300 jobs; every job must be claimed exactly once."""
    insert_jobs(engine, 300)
    start = threading.Barrier(8)
    claimed_by: dict[str, list[uuid.UUID]] = {}

    def claimer(name: str) -> None:
        mine: list[uuid.UUID] = []
        start.wait()  # maximise overlap
        while batch := _claim(engine, name, limit=3):
            mine.extend(j.id for j in batch)
        claimed_by[name] = mine

    threads = [threading.Thread(target=claimer, args=(f"w{i}",)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)

    everything = [j for ids in claimed_by.values() for j in ids]
    assert len(everything) == 300
    assert len(set(everything)) == 300          # no job claimed twice
    assert sum(1 for ids in claimed_by.values() if ids) > 1  # work really was shared
    dupes = Counter(everything).most_common(1)[0][1]
    assert dupes == 1


# --- finish (fencing) ---------------------------------------------------------------

def test_complete_with_current_token(engine: Engine) -> None:
    insert_jobs(engine, 1)
    [job] = _claim(engine)

    with Session(engine) as s, s.begin():
        assert complete_job(s, job.id, job.lease_token, {"answer": 42}) is True

    row = job_row(engine, job.id)
    assert row.status == "COMPLETED"
    assert row.result == {"answer": 42}
    assert row.lease_owner is None and row.lease_expires_at is None
    assert row.finished_at is not None and row.duration_ms is not None
    assert _attempts(engine, job.id)[0][3] == "SUCCEEDED"
    assert _events(engine, job.id) == [("QUEUED", "RUNNING"), ("RUNNING", "COMPLETED")]


def test_stale_token_cannot_overwrite(engine: Engine) -> None:
    """A worker whose lease was taken over must not be able to write a result."""
    insert_jobs(engine, 1)
    [job] = _claim(engine, "slow-worker")
    with engine.begin() as conn:  # simulate: lease expired and someone re-claimed it
        conn.execute(text("UPDATE jobs SET lease_token = lease_token + 1, lease_owner = 'new-owner' "
                          "WHERE id = :id"), {"id": job.id})

    with Session(engine) as s, s.begin():
        assert complete_job(s, job.id, job.lease_token, {"stale": True}) is False

    row = job_row(engine, job.id)
    assert row.status == "RUNNING" and row.lease_owner == "new-owner"
    assert row.result is None


def test_cannot_finish_twice(engine: Engine) -> None:
    insert_jobs(engine, 1)
    [job] = _claim(engine)
    with Session(engine) as s, s.begin():
        assert complete_job(s, job.id, job.lease_token, {}) is True
    with Session(engine) as s, s.begin():
        assert fail_attempt(s, job.id, job.lease_token, "late failure") is None
    assert job_row(engine, job.id).status == "COMPLETED"


# --- retry decision -------------------------------------------------------------------

def test_failure_with_attempts_left_schedules_a_retry(engine: Engine) -> None:
    insert_jobs(engine, 1, max_attempts=3)
    [job] = _claim(engine)
    with Session(engine) as s, s.begin():
        status = fail_attempt(s, job.id, job.lease_token, "RuntimeError: boom", retry_delay=30)

    assert status == JobStatus.RETRYING
    row = job_row(engine, job.id)
    assert row.status == "RETRYING" and row.last_error == "RuntimeError: boom"
    assert row.lease_owner is None and row.finished_at is None
    wait = (row.run_at - row.updated_at).total_seconds()
    assert 29 <= wait <= 31  # parked for the backoff delay
    assert _attempts(engine, job.id)[0][3:] == ("ERROR", "RuntimeError: boom")
    with engine.connect() as conn:
        msg = conn.execute(text("SELECT message FROM job_events WHERE to_status = 'RETRYING'")).scalar_one()
    assert msg == "attempt 1 error; retrying in 30.0s"


def test_last_attempt_failure_goes_to_dead_letter(engine: Engine) -> None:
    insert_jobs(engine, 1, max_attempts=1)
    [job] = _claim(engine)
    with Session(engine) as s, s.begin():
        status = fail_attempt(s, job.id, job.lease_token, "boom", retry_delay=30)

    assert status == JobStatus.DEAD
    row = job_row(engine, job.id)
    assert row.dead_lettered_at is not None and row.finished_at is not None


def test_permanent_error_is_not_retried(engine: Engine) -> None:
    insert_jobs(engine, 1, max_attempts=5)
    [job] = _claim(engine)
    with Session(engine) as s, s.begin():
        status = fail_attempt(s, job.id, job.lease_token, "bad payload", permanent=True)

    assert status == JobStatus.FAILED
    assert job_row(engine, job.id).dead_lettered_at is None


# --- lease renewal ----------------------------------------------------------------------

def test_renewal_extends_only_leases_still_owned(engine: Engine) -> None:
    insert_jobs(engine, 2)
    a, b = _claim(engine, "w1", limit=2, lease=5)
    with engine.begin() as conn:  # b gets taken over by someone else
        conn.execute(text("UPDATE jobs SET lease_token = lease_token + 1 WHERE id = :id"), {"id": b.id})
    before = job_row(engine, a.id).lease_expires_at

    with Session(engine) as s, s.begin():
        still_mine = renew_leases(s, "w1", [(a.id, a.lease_token), (b.id, b.lease_token)], 60)

    assert still_mine == {a.id}
    assert job_row(engine, a.id).lease_expires_at > before

def test_released_job_can_be_claimed_again(engine: Engine) -> None:
    insert_jobs(engine, 1)
    [first] = _claim(engine, "w1")
    with Session(engine) as s, s.begin():
        assert release_job(s, first.id, first.lease_token, "shutdown") is True
    assert job_row(engine, first.id).status == "QUEUED"

    [second] = _claim(engine, "w2")
    assert second.id == first.id
    assert (second.attempt, second.lease_token) == (2, 2)
    assert [a[3] for a in _attempts(engine, first.id)] == ["CANCELLED", None]
