"""Phase 9: metrics from every process, state gauges, worker heartbeats."""

from __future__ import annotations

import os
import subprocess
import sys
import urllib.request
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from prometheus_client import REGISTRY
from prometheus_client.parser import text_string_to_metric_families
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.api.main import create_app
from app.config import Settings, get_settings
from app.db import get_redis, reset_clients
from app.dispatcher.main import Dispatcher
from app.queue.claiming import claim_jobs
from app.workers_registry import list_workers
from tests.integration.conftest import (
    BACKEND_DIR,
    FAST,
    insert_jobs,
    running_worker,
    status_of,
    stop_gracefully,
    wait_until,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def client(engine: Engine) -> Iterator[TestClient]:
    with TestClient(create_app()) as c:
        yield c


def _scrape(text: str) -> dict[tuple[str, tuple[tuple[str, str], ...]], float]:
    out = {}
    for family in text_string_to_metric_families(text):
        for s in family.samples:
            out[(s.name, tuple(sorted(s.labels.items())))] = s.value
    return out


def _value(name: str, **labels: str) -> float:
    return REGISTRY.get_sample_value(name, labels) or 0.0


# --- state gauges (read from PostgreSQL at scrape time) ------------------------------

def test_metrics_endpoint_reports_job_state_from_the_database(client: TestClient, engine: Engine) -> None:
    insert_jobs(engine, 3, status="QUEUED", run_at_offset_seconds=-30)
    insert_jobs(engine, 2, status="DEAD")

    resp = client.get("/metrics")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/plain")
    m = _scrape(resp.text)

    assert m[("queuepilot_database_up", ())] == 1
    assert m[("queuepilot_jobs", (("status", "QUEUED"),))] == 3
    assert m[("queuepilot_jobs", (("status", "DEAD"),))] == 2
    assert m[("queuepilot_jobs", (("status", "RUNNING"),))] == 0
    assert m[("queuepilot_oldest_queued_job_age_seconds", ())] >= 29


def test_submissions_and_replays_are_counted(client: TestClient) -> None:
    created = _value("queuepilot_jobs_submitted_total", job_type="demo.echo")
    replays = _value("queuepilot_idempotent_replays_total")
    body = {"job_type": "demo.echo", "payload": {}}
    client.post("/jobs", json=body, headers={"Idempotency-Key": "metrics-1"})
    client.post("/jobs", json=body, headers={"Idempotency-Key": "metrics-1"})

    assert _value("queuepilot_jobs_submitted_total", job_type="demo.echo") == created + 1
    assert _value("queuepilot_idempotent_replays_total") == replays + 1


# --- worker metrics -------------------------------------------------------------------

def test_worker_counts_outcomes_and_durations(engine: Engine, settings: Settings) -> None:
    ok_before = _value("queuepilot_jobs_executed_total", job_type="demo.echo", outcome="succeeded")
    err_before = _value("queuepilot_jobs_executed_total", job_type="demo.fail", outcome="error")
    dur_before = _value("queuepilot_job_execution_seconds_count", job_type="demo.echo")

    [ok] = insert_jobs(engine, 1, job_type="demo.echo")
    [bad] = insert_jobs(engine, 1, job_type="demo.fail", max_attempts=1)
    with running_worker(settings, **FAST):
        assert wait_until(lambda: status_of(engine, ok) == "COMPLETED" and status_of(engine, bad) == "DEAD", 20)

    assert _value("queuepilot_jobs_executed_total", job_type="demo.echo", outcome="succeeded") == ok_before + 1
    assert _value("queuepilot_jobs_executed_total", job_type="demo.fail", outcome="error") == err_before + 1
    assert _value("queuepilot_job_execution_seconds_count", job_type="demo.echo") == dur_before + 1
    assert _value("queuepilot_worker_jobs_running") == 0


def test_dispatcher_counts_recoveries_and_promotions(engine: Engine, settings: Settings) -> None:
    import time

    recovered = _value("queuepilot_jobs_recovered_total")
    promoted = _value("queuepilot_jobs_promoted_total")
    insert_jobs(engine, 2)
    with Session(engine) as s, s.begin():
        claim_jobs(s, "dead-worker", 2, lease_seconds=0.05)
    insert_jobs(engine, 3, status="PENDING", run_at_offset_seconds=-1)
    time.sleep(0.2)

    # Long backoff so the 2 recovered jobs aren't also promoted in this same pass.
    result = Dispatcher(settings.model_copy(update={"backoff_base_seconds": 60, "backoff_max_seconds": 120})).tick()

    assert (result.reaped, result.promoted) == (2, 3)
    assert _value("queuepilot_jobs_recovered_total") == recovered + 2
    assert _value("queuepilot_jobs_promoted_total") == promoted + 3


# --- heartbeats ------------------------------------------------------------------------

def test_worker_heartbeat_shows_running_jobs_and_disappears_on_stop(
    client: TestClient, engine: Engine, settings: Settings
) -> None:
    [job_id] = insert_jobs(engine, 1, job_type="demo.sleep", payload={"seconds": 3})
    with running_worker(settings, **FAST) as worker:
        def visible() -> bool:
            ws = client.get("/workers").json()["workers"]
            return any(w["worker_id"] == worker.worker_id and str(job_id) in w["running_job_ids"] for w in ws)
        assert wait_until(visible, timeout=10)

        ttl = get_redis().ttl(f"{get_settings().redis_key_prefix}:worker:{worker.worker_id}")
        assert 0 < ttl <= 6  # expires by itself ~3 missed beats after a crash
        metrics = _scrape(client.get("/metrics").text)
        assert metrics[("queuepilot_workers_alive", ())] == 1

    assert client.get("/workers").json() == {"available": True, "workers": []}  # removed on clean stop


def test_workers_endpoint_reports_redis_outage(engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:1/0")
    get_settings.cache_clear()
    reset_clients()
    with TestClient(create_app()) as c:
        assert c.get("/workers").json() == {"available": False, "workers": []}
        assert _scrape(c.get("/metrics").text)[("queuepilot_workers_alive", ())] == -1


def test_worker_process_serves_its_own_metrics(engine: Engine, tmp_path: Path) -> None:
    port = 9199
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
    proc = subprocess.Popen(
        [sys.executable, "-m", "app.worker", "--metrics-port", str(port), "--worker-id", "metrics-probe"],
        cwd=BACKEND_DIR, env={**os.environ, "POLL_INTERVAL_SECONDS": "0.5"}, creationflags=flags,
        stdout=(tmp_path / "w.log").open("wb"), stderr=subprocess.STDOUT,
    )
    try:
        def scrape() -> str:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/metrics", timeout=2) as r:
                    return r.read().decode()
            except OSError:
                return ""
        assert wait_until(lambda: "queuepilot_worker_jobs_running" in scrape(), timeout=30)
        assert wait_until(lambda: any(w["worker_id"] == "metrics-probe" for w in list_workers(get_redis())), 10)
    finally:
        assert stop_gracefully(proc) == 0
