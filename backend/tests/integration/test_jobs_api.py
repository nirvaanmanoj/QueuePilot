"""Job submission and status APIs against real PostgreSQL + Redis."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import redis
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.api.main import create_app
from app.api.routes import jobs as jobs_routes
from app.db import get_redis
from app.queue.signals import wakeup_key

pytestmark = pytest.mark.integration


@pytest.fixture
def client(engine: Engine) -> Iterator[TestClient]:
    get_redis().delete(wakeup_key())
    with TestClient(create_app()) as c:
        yield c


def _submit(client: TestClient, **body: Any) -> dict[str, Any]:
    body.setdefault("job_type", "demo.echo")
    resp = client.post("/jobs", json=body)
    assert resp.status_code == 201, resp.text
    return resp.json()


# --- submission -----------------------------------------------------------------

def test_submit_creates_queued_job_with_event_and_signal(client: TestClient, engine: Engine) -> None:
    resp = client.post("/jobs", json={"job_type": "demo.echo", "payload": {"doc": "d-1"}})

    assert resp.status_code == 201
    job = resp.json()
    assert resp.headers["location"] == f"/jobs/{job['id']}"
    assert job["status"] == "QUEUED"
    assert job["payload"] == {"doc": "d-1"}
    assert job["attempts"] == 0
    assert job["max_attempts"] == 5 and job["timeout_seconds"] == 60  # defaults from settings
    assert [(e["from_status"], e["to_status"]) for e in job["events"]] == [(None, "QUEUED")]

    with engine.connect() as conn:  # really persisted, not just echoed back
        assert conn.execute(text("SELECT status FROM jobs WHERE id = :id"), {"id": job["id"]}).scalar_one() == "QUEUED"
    assert get_redis().llen(wakeup_key()) == 1  # doorbell rang once


def test_future_run_at_is_pending_and_does_not_wake_workers(client: TestClient) -> None:
    run_at = datetime.now(UTC) + timedelta(hours=1)
    job = _submit(client, run_at=run_at.isoformat())

    assert job["status"] == "PENDING"
    assert datetime.fromisoformat(job["run_at"]) == run_at
    assert job["events"][0]["message"].startswith("scheduled for")
    assert get_redis().llen(wakeup_key()) == 0


def test_past_run_at_is_queued_immediately(client: TestClient) -> None:
    job = _submit(client, run_at=(datetime.now(UTC) - timedelta(minutes=5)).isoformat())
    assert job["status"] == "QUEUED"


def test_per_job_overrides_are_respected(client: TestClient) -> None:
    job = _submit(client, priority=9, max_attempts=2, timeout_seconds=5)
    assert (job["priority"], job["max_attempts"], job["timeout_seconds"]) == (9, 2, 5)


def test_submission_succeeds_when_redis_is_down(client: TestClient, engine: Engine) -> None:
    dead = redis.Redis.from_url("redis://127.0.0.1:1/0", socket_connect_timeout=0.5)
    client.app.dependency_overrides[get_redis] = lambda: dead  # type: ignore[attr-defined]

    job = _submit(client)

    assert job["status"] == "QUEUED"
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM jobs")).scalar_one() == 1


def test_workers_are_signalled_only_after_commit(
    client: TestClient, engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[int] = []

    def spy(_client: object, count: int = 1) -> bool:
        # A *separate* connection only sees committed data.
        with engine.connect() as conn:
            seen.append(conn.execute(text("SELECT count(*) FROM jobs")).scalar_one())
        return True

    monkeypatch.setattr(jobs_routes, "notify_jobs_available", spy)
    _submit(client)
    assert seen == [1]


def test_concurrent_submissions_get_unique_ids(client: TestClient) -> None:
    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(lambda i: _submit(client, payload={"i": i}), range(30)))
    assert len({r["id"] for r in results}) == 30


# --- reading --------------------------------------------------------------------

def test_get_job_returns_details(client: TestClient) -> None:
    job = _submit(client, payload={"k": "v"})
    resp = client.get(f"/jobs/{job['id']}")
    assert resp.status_code == 200
    assert resp.json()["payload"] == {"k": "v"}
    assert resp.json()["attempt_history"] == []


def test_get_unknown_job_is_404(client: TestClient) -> None:
    resp = client.get(f"/jobs/{uuid.uuid4()}")
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "not_found"


def test_list_paginates_newest_first_without_overlap(client: TestClient) -> None:
    created = [_submit(client, payload={"n": n})["id"] for n in range(5)]

    pages: list[list[str]] = []
    cursor: str | None = None
    while True:
        params: dict[str, Any] = {"limit": 2}
        if cursor:
            params["cursor"] = cursor
        body = client.get("/jobs", params=params).json()
        pages.append([j["id"] for j in body["items"]])
        cursor = body["next_cursor"]
        if cursor is None:
            break

    assert [len(p) for p in pages] == [2, 2, 1]
    assert [i for p in pages for i in p] == list(reversed(created))


def test_pagination_is_stable_when_new_jobs_arrive(client: TestClient) -> None:
    for n in range(4):
        _submit(client, payload={"n": n})
    first = client.get("/jobs", params={"limit": 2}).json()
    _submit(client, payload={"n": "late"})  # arrives between page requests
    second = client.get("/jobs", params={"limit": 2, "cursor": first["next_cursor"]}).json()

    first_ids = {j["id"] for j in first["items"]}
    second_ids = {j["id"] for j in second["items"]}
    assert first_ids.isdisjoint(second_ids)
    assert len(second_ids) == 2


def test_list_filters_by_status_and_type(client: TestClient) -> None:
    _submit(client, job_type="demo.sleep")
    _submit(client, job_type="demo.echo")
    _submit(client, job_type="demo.echo",
            run_at=(datetime.now(UTC) + timedelta(hours=1)).isoformat())

    def ids(**params: Any) -> int:
        return len(client.get("/jobs", params=params).json()["items"])

    assert ids(status="QUEUED") == 2
    assert ids(status="PENDING") == 1
    assert ids(status=["QUEUED", "PENDING"]) == 3
    assert ids(job_type="demo.echo") == 2
    assert ids(job_type="demo.echo", status="QUEUED") == 1
    assert ids(status="DEAD") == 0


def test_list_rejects_bad_parameters(client: TestClient) -> None:
    assert client.get("/jobs", params={"status": "NOPE"}).status_code == 422
    assert client.get("/jobs", params={"limit": 0}).status_code == 422
    assert client.get("/jobs", params={"limit": 201}).status_code == 422
    bad_cursor = client.get("/jobs", params={"cursor": "garbage"})
    assert bad_cursor.status_code == 400
    assert bad_cursor.json()["error"]["message"] == "invalid cursor"


def test_stats_summary_counts_by_status(client: TestClient) -> None:
    for _ in range(3):
        _submit(client)
    _submit(client, run_at=(datetime.now(UTC) + timedelta(hours=1)).isoformat())

    stats = client.get("/stats/summary").json()
    assert stats["total"] == 4
    assert stats["queue_depth"] == 3
    assert stats["scheduled"] == 1
    assert stats["by_status"]["QUEUED"] == 3
    assert stats["by_status"]["PENDING"] == 1
    assert set(stats["by_status"]) == {
        "PENDING", "QUEUED", "RUNNING", "COMPLETED", "FAILED", "RETRYING", "DEAD"
    }


def test_unknown_job_type_is_rejected(client: TestClient) -> None:
    resp = client.post("/jobs", json={"job_type": "no.such.handler"})
    assert resp.status_code == 422
    err = resp.json()["error"]
    assert err["code"] == "unknown_job_type"
    assert "demo.echo" in err["details"]["registered_job_types"]


# --- monitoring endpoints (Phase 7) ----------------------------------------------

def test_stats_include_timings_and_retry_statistics(client: TestClient, engine: Engine) -> None:
    from tests.integration.conftest import insert_jobs

    ids = insert_jobs(engine, 4, status="COMPLETED")
    with engine.begin() as conn:
        for i, (job_id, ms) in enumerate(zip(ids, [100, 200, 300, 400], strict=True)):
            conn.execute(text("UPDATE jobs SET duration_ms = :ms, attempts = :a, finished_at = now() "
                              "WHERE id = :id"), {"ms": ms, "a": 1 + (i % 2) * 2, "id": job_id})
            conn.execute(text("INSERT INTO job_attempts (job_id, attempt_number, worker_id, lease_token, outcome) "
                              "VALUES (:id, 1, 'w', 1, 'SUCCEEDED')"), {"id": job_id})
        conn.execute(text("INSERT INTO job_attempts (job_id, attempt_number, worker_id, lease_token, outcome) "
                          "VALUES (:id, 2, 'w', 2, 'TIMEOUT')"), {"id": ids[1]})

    stats = client.get("/stats/summary").json()
    assert stats["avg_duration_ms"] == 250
    assert 370 <= stats["p95_duration_ms"] <= 400
    assert stats["completed_last_minute"] == 4
    assert stats["retries"]["jobs_with_retries"] == 2          # two jobs had attempts = 3
    assert stats["retries"]["total_retries"] == 4              # 2 + 2
    assert stats["retries"]["attempts_by_outcome"]["SUCCEEDED"] == 4
    assert stats["retries"]["attempts_by_outcome"]["TIMEOUT"] == 1
    assert stats["retries"]["attempts_by_outcome"]["LEASE_EXPIRED"] == 0


def test_stats_on_empty_system(client: TestClient) -> None:
    stats = client.get("/stats/summary").json()
    assert stats["total"] == 0 and stats["avg_duration_ms"] is None and stats["p95_duration_ms"] is None


def test_recent_events_newest_first_with_job_type(client: TestClient) -> None:
    a = _submit(client, job_type="demo.echo")
    b = _submit(client, job_type="demo.sleep")
    events = client.get("/events/recent", params={"limit": 10}).json()
    assert [e["job_id"] for e in events[:2]] == [b["id"], a["id"]]
    assert events[0]["job_type"] == "demo.sleep" and events[0]["to_status"] == "QUEUED"
    assert len(client.get("/events/recent", params={"limit": 1}).json()) == 1


def test_job_types_lists_registered_handlers(client: TestClient) -> None:
    types = client.get("/job-types").json()
    assert {"demo.echo", "demo.flaky", "demo.sleep"} <= set(types)
