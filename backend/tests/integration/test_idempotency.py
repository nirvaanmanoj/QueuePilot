"""Duplicate-submission protection via Idempotency-Key."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.api.main import create_app
from app.db import get_redis
from app.queue.signals import wakeup_key

pytestmark = pytest.mark.integration

BODY = {"job_type": "demo.echo", "payload": {"document_id": "doc-42"}}


@pytest.fixture
def client(engine: Engine) -> Iterator[TestClient]:
    with TestClient(create_app()) as c:
        yield c


def _post(client: TestClient, body: dict[str, Any], key: str | None) -> Any:
    headers = {"Idempotency-Key": key} if key is not None else {}
    return client.post("/jobs", json=body, headers=headers)


def _count(engine: Engine, sql: str) -> int:
    with engine.connect() as conn:
        return conn.execute(text(sql)).scalar_one()


def test_repeat_with_same_key_returns_the_same_job(client: TestClient, engine: Engine) -> None:
    first = _post(client, BODY, "order-42")
    second = _post(client, BODY, "order-42")

    assert first.status_code == 201
    assert second.status_code == 200
    assert second.headers["idempotent-replayed"] == "true"
    assert "idempotent-replayed" not in first.headers
    assert second.json()["id"] == first.json()["id"]
    assert second.json()["idempotency_key"] == "order-42"
    assert _count(engine, "SELECT count(*) FROM jobs") == 1
    assert _count(engine, "SELECT count(*) FROM job_events") == 1  # replay wrote nothing
    assert get_redis().llen(wakeup_key()) == 1                     # workers woken once


def test_same_key_with_different_request_is_a_conflict(client: TestClient, engine: Engine) -> None:
    original = _post(client, BODY, "order-42").json()

    for changed in (
        {**BODY, "payload": {"document_id": "doc-99"}},
        {**BODY, "priority": 9},
        {**BODY, "job_type": "demo.sleep"},
    ):
        resp = _post(client, changed, "order-42")
        assert resp.status_code == 409
        err = resp.json()["error"]
        assert err["code"] == "conflict"
        assert err["details"]["existing_job_id"] == original["id"]
    assert _count(engine, "SELECT count(*) FROM jobs") == 1


def test_without_a_key_every_request_creates_a_job(client: TestClient, engine: Engine) -> None:
    ids = {_post(client, BODY, None).json()["id"] for _ in range(3)}
    assert len(ids) == 3


def test_different_keys_create_different_jobs(client: TestClient) -> None:
    a = _post(client, BODY, "key-a").json()["id"]
    b = _post(client, BODY, "key-b").json()["id"]
    assert a != b


def test_concurrent_duplicates_create_exactly_one_job(client: TestClient, engine: Engine) -> None:
    """20 identical requests released at the same instant (a client retry storm)."""
    start = Barrier(20)

    def send(_: int) -> tuple[int, str]:
        start.wait()
        resp = _post(client, BODY, "storm-1")
        return resp.status_code, resp.json()["id"]

    with ThreadPoolExecutor(max_workers=20) as pool:
        results = list(pool.map(send, range(20)))

    codes = Counter(code for code, _ in results)
    assert codes == {201: 1, 200: 19}
    assert len({job_id for _, job_id in results}) == 1
    assert _count(engine, "SELECT count(*) FROM jobs") == 1


def test_replay_reports_current_state(client: TestClient, engine: Engine) -> None:
    job = _post(client, BODY, "k-done").json()
    with engine.begin() as conn:
        conn.execute(text("UPDATE jobs SET status = 'COMPLETED' WHERE id = :id"), {"id": job["id"]})

    replay = _post(client, BODY, "k-done")
    assert replay.status_code == 200
    assert replay.json()["status"] == "COMPLETED"


def test_replay_does_not_wake_workers_again(client: TestClient) -> None:
    _post(client, BODY, "k-bell")
    _post(client, BODY, "k-bell")
    _post(client, BODY, "k-bell")
    assert get_redis().llen(wakeup_key()) == 1


@pytest.mark.parametrize("bad_key", ["", "has space", "x" * 201, "tab\there", "ünïcode"])
def test_malformed_keys_are_rejected(client: TestClient, bad_key: str) -> None:
    try:
        resp = _post(client, BODY, bad_key)
    except UnicodeEncodeError:
        return  # HTTP headers can't even carry it; rejected before reaching us
    assert resp.status_code == 422
    assert resp.json()["error"]["details"][0]["field"] == "header.Idempotency-Key"


def test_fingerprint_is_stored(client: TestClient, engine: Engine) -> None:
    job = _post(client, BODY, "k-hash").json()
    with engine.connect() as conn:
        h = conn.execute(text("SELECT payload_hash FROM jobs WHERE id = :id"), {"id": job["id"]}).scalar_one()
    assert len(h) == 64  # sha-256 hex
