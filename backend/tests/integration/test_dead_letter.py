"""Dead-letter queue listing and manual / bulk retry."""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.api.main import create_app
from app.config import Settings
from app.db import get_redis
from app.queue.signals import wakeup_key
from tests.integration.conftest import (
    FAST,
    attempts_of,
    insert_jobs,
    job_row,
    running_dispatcher,
    running_worker,
    status_counts,
    status_of,
    wait_until,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def client(engine: Engine) -> Iterator[TestClient]:
    with TestClient(create_app()) as c:
        yield c


def _dead(engine: Engine, n: int, job_type: str = "demo.echo", **kw: object) -> list[uuid.UUID]:
    ids = insert_jobs(engine, n, job_type=job_type, status="DEAD", **kw)  # type: ignore[arg-type]
    with engine.begin() as conn:
        conn.execute(text("UPDATE jobs SET attempts = max_attempts, dead_lettered_at = now(), "
                          "finished_at = now(), last_error = 'boom' WHERE id = ANY(:ids)"), {"ids": ids})
    return ids


# --- listing --------------------------------------------------------------------------

def test_dead_letter_lists_only_dead_jobs(client: TestClient, engine: Engine) -> None:
    dead = _dead(engine, 3)
    insert_jobs(engine, 2, status="FAILED")
    insert_jobs(engine, 2, status="COMPLETED")

    body = client.get("/dead-letter").json()

    assert {j["id"] for j in body["items"]} == {str(i) for i in dead}
    assert all(j["status"] == "DEAD" and j["dead_lettered_at"] for j in body["items"])
    assert all(j["last_error"] == "boom" for j in body["items"])


def test_dead_letter_filters_by_type(client: TestClient, engine: Engine) -> None:
    _dead(engine, 2, job_type="demo.echo")
    _dead(engine, 1, job_type="demo.fail")
    assert len(client.get("/dead-letter", params={"job_type": "demo.fail"}).json()["items"]) == 1


# --- single retry ---------------------------------------------------------------------

def test_manual_retry_of_dead_job_lets_it_succeed(
    client: TestClient, engine: Engine, settings: Settings
) -> None:
    """A flaky job dies after 1 attempt; a human grants 3 more and it recovers."""
    [job_id] = insert_jobs(engine, 1, job_type="demo.flaky", payload={"fail_times": 2}, max_attempts=1)
    with running_dispatcher(settings, **FAST), running_worker(settings, **FAST):
        assert wait_until(lambda: status_of(engine, job_id) == "DEAD", timeout=20)

        resp = client.post(f"/jobs/{job_id}/retry", json={"extra_attempts": 3})
        assert resp.status_code == 200
        # The live worker may already have picked it up by the time the reply is written.
        assert resp.json()["status"] in ("QUEUED", "RUNNING")
        assert resp.json()["max_attempts"] == 4  # 1 used + 3 more
        assert resp.json()["dead_lettered_at"] is None

        assert wait_until(lambda: status_of(engine, job_id) == "COMPLETED", timeout=30)

    assert [a.outcome for a in attempts_of(engine, job_id)] == ["ERROR", "ERROR", "SUCCEEDED"]
    events = client.get(f"/jobs/{job_id}").json()["events"]
    manual = [e for e in events if e["message"] and e["message"].startswith("manual retry")]
    assert len(manual) == 1 and manual[0]["from_status"] == "DEAD"


def test_failed_job_can_be_retried(client: TestClient, engine: Engine) -> None:
    [job_id] = insert_jobs(engine, 1, status="FAILED")
    resp = client.post(f"/jobs/{job_id}/retry")
    assert resp.status_code == 200
    assert job_row(engine, job_id).status == "QUEUED"
    assert get_redis().llen(wakeup_key()) == 1


@pytest.mark.parametrize("status", ["QUEUED", "PENDING", "RETRYING", "COMPLETED"])
def test_only_failed_or_dead_jobs_can_be_retried(client: TestClient, engine: Engine, status: str) -> None:
    [job_id] = insert_jobs(engine, 1, status=status)
    resp = client.post(f"/jobs/{job_id}/retry")
    assert resp.status_code == 409
    assert resp.json()["error"]["details"]["status"] == status
    assert job_row(engine, job_id).status == status  # untouched


def test_retry_unknown_job_is_404(client: TestClient) -> None:
    assert client.post(f"/jobs/{uuid.uuid4()}/retry").status_code == 404


@pytest.mark.parametrize("extra", [0, 21])
def test_extra_attempts_bounds(client: TestClient, engine: Engine, extra: int) -> None:
    [job_id] = _dead(engine, 1)
    assert client.post(f"/jobs/{job_id}/retry", json={"extra_attempts": extra}).status_code == 422


def test_retry_twice_in_a_row_is_a_conflict(client: TestClient, engine: Engine) -> None:
    [job_id] = _dead(engine, 1)
    assert client.post(f"/jobs/{job_id}/retry").status_code == 200
    assert client.post(f"/jobs/{job_id}/retry").status_code == 409  # already QUEUED


def test_retry_beyond_the_old_50_attempt_cap(client: TestClient, engine: Engine) -> None:
    """Migration 0002: repeated manual retries can push max_attempts past 50."""
    [job_id] = _dead(engine, 1, max_attempts=50)
    resp = client.post(f"/jobs/{job_id}/retry", json={"extra_attempts": 20})
    assert resp.status_code == 200
    assert resp.json()["max_attempts"] == 70


# --- bulk retry -----------------------------------------------------------------------

def test_bulk_retry_by_type_then_including_failed(client: TestClient, engine: Engine) -> None:
    _dead(engine, 5, job_type="demo.echo")
    _dead(engine, 3, job_type="demo.fail")
    insert_jobs(engine, 2, status="FAILED")

    first = client.post("/dead-letter/retry", params={"job_type": "demo.echo"}).json()
    assert first["retried"] == 5
    assert status_counts(engine) == {"QUEUED": 5, "DEAD": 3, "FAILED": 2}

    second = client.post("/dead-letter/retry", params={"include_failed": "true"}).json()
    assert second["retried"] == 5
    assert status_counts(engine) == {"QUEUED": 10}
    assert get_redis().llen(wakeup_key()) == 10


def test_bulk_retry_respects_limit(client: TestClient, engine: Engine) -> None:
    _dead(engine, 10)
    assert client.post("/dead-letter/retry", params={"limit": 4}).json()["retried"] == 4
    assert status_counts(engine) == {"QUEUED": 4, "DEAD": 6}


def test_bulk_retry_with_nothing_to_do(client: TestClient) -> None:
    assert client.post("/dead-letter/retry").json() == {"retried": 0, "job_ids": []}
