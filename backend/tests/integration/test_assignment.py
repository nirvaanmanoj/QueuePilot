"""Task routing: work only reaches workers allowed to take it."""

from __future__ import annotations

import threading
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.api.main import create_app
from app.config import Settings
from app.queue.claiming import claim_jobs
from app.worker.main import Worker
from tests.integration.conftest import (
    FAST,
    attempts_of,
    insert_jobs,
    job_row,
    running_dispatcher,
    status_of,
    wait_until,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def client(engine: Engine) -> Iterator[TestClient]:
    with TestClient(create_app()) as c:
        yield c


def _assign(engine: Engine, ids: list[uuid.UUID], **target: str) -> None:
    column, value = next(iter(target.items()))
    with engine.begin() as conn:
        conn.execute(text(f"UPDATE jobs SET {column} = :v WHERE id = ANY(:ids)"), {"v": value, "ids": ids})


def _claim(engine: Engine, name: str, roles: list[str] | None, limit: int = 100, lease: float = 30) -> set[uuid.UUID]:
    with Session(engine) as s, s.begin():
        return {j.id for j in claim_jobs(s, name, limit, lease, roles)}


def test_each_worker_gets_only_what_it_may_take(engine: Engine) -> None:
    anyone, writer, data, for_ben = (insert_jobs(engine, 1) for _ in range(4))
    _assign(engine, writer, role="writer")
    _assign(engine, data, role="data")
    _assign(engine, for_ben, assigned_worker="Ben")

    assert _claim(engine, "Ana", ["writer"]) == {*anyone, *writer}
    assert _claim(engine, "Cara", ["writer"]) == set()      # not her role, not her name
    assert _claim(engine, "Ben", ["web"]) == set(for_ben)   # addressed by name beats role
    assert _claim(engine, "Dev", None) == set(data)         # no roles given = covers all


def test_blocked_urgent_work_does_not_hold_up_others(engine: Engine) -> None:
    urgent = insert_jobs(engine, 50, priority=9)
    _assign(engine, urgent, assigned_worker="Offline")
    normal = insert_jobs(engine, 1, priority=1)
    assert _claim(engine, "Ana", None, limit=1) == set(normal)


def test_racing_workers_never_cross_lanes(engine: Engine) -> None:
    writer, data, anyone = (insert_jobs(engine, 60) for _ in range(3))
    _assign(engine, writer, role="writer")
    _assign(engine, data, role="data")
    got: dict[str, set[uuid.UUID]] = {}
    start = threading.Barrier(6)

    def work(name: str, role: str) -> None:
        mine: set[uuid.UUID] = set()
        start.wait()
        while batch := _claim(engine, name, [role], limit=3):
            mine |= batch
        got[name] = mine

    threads = [threading.Thread(target=work, args=(f"{r}{i}", r)) for r in ("writer", "data") for i in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)

    assert sum(len(ids) for ids in got.values()) == 180                    # nothing taken twice...
    assert set().union(*got.values()) == {*writer, *data, *anyone}         # ...and nothing missed
    for name, ids in got.items():
        assert not ids & set(data if name.startswith("writer") else writer)


def test_recovered_task_goes_back_to_the_right_role(engine: Engine, settings: Settings) -> None:
    """The writer dies mid-task: a data clerk must not pick it up, another writer must."""
    [job_id] = insert_jobs(engine, 1)
    _assign(engine, [job_id], role="writer")
    assert _claim(engine, "Ana", ["writer"], lease=1) == {job_id}  # then never heard from again

    fast = settings.model_copy(update=FAST)
    workers = [Worker(fast, concurrency=1, worker_id=n, roles=[r]) for n, r in (("Ben", "data"), ("Cara", "writer"))]
    threads = [threading.Thread(target=w.run, daemon=True) for w in workers]
    for t in threads:
        t.start()
    try:
        with running_dispatcher(settings, **FAST):
            assert wait_until(lambda: status_of(engine, job_id) == "COMPLETED", timeout=30)
    finally:
        for w in workers:
            w.request_stop()
        for t in threads:
            t.join(timeout=30)
    assert [(a.worker_id, a.outcome) for a in attempts_of(engine, job_id)] == [
        ("Ana", "LEASE_EXPIRED"), ("Cara", "SUCCEEDED")]


def test_api_accepts_and_changes_assignment(client: TestClient, engine: Engine) -> None:
    body: dict[str, Any] = {"job_type": "text.analyse", "payload": {"text": "hi there"}, "assigned_worker": "Zoe"}
    job = client.post("/jobs", json=body).json()
    assert (job["role"], job["assigned_worker"], job["status"]) == (None, "Zoe", "QUEUED")
    assert _claim(engine, "Ana", None) == set()  # Zoe is away, so it waits

    moved = client.post(f"/jobs/{job['id']}/assign", json={"role": "writer"}).json()
    assert (moved["role"], moved["assigned_worker"]) == ("writer", None)
    assert moved["events"][-1]["message"] == "assigned to Writer"
    assert _claim(engine, "Ana", ["writer"]) == {uuid.UUID(job["id"])}

    assert client.post(f"/jobs/{job['id']}/assign", json={}).status_code == 409  # already being done
    assert job_row(engine, job["id"]).role == "writer"
    assert client.post(f"/jobs/{uuid.uuid4()}/assign", json={}).status_code == 404
    assert client.post("/jobs", json={**body, "role": "writer"}).status_code == 422


def test_task_types_endpoint(client: TestClient) -> None:
    types = {t["job_type"]: t for t in client.get("/task-types").json()}
    assert types["web.check"]["title"] == "Check a website"


def test_example_endpoint(client: TestClient) -> None:
    one, two = (client.get("/task-types/team.split/example", params={"n": n}).json() for n in (1, 2))
    assert one["names"] and one != two
    assert client.get("/task-types/demo.crash/example").status_code == 404
