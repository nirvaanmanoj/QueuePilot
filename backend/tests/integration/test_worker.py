"""The worker end to end: real PostgreSQL, Redis and child processes."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.api.main import create_app
from app.config import Settings, get_settings
from app.db import reset_clients
from tests.integration.conftest import attempts_of as _attempts
from tests.integration.conftest import (
    insert_jobs,
    job_row,
    running_worker,
    status_counts,
    wait_until,
)
from tests.integration.conftest import spawn_worker as _spawn_worker
from tests.integration.conftest import status_of as _status
from tests.integration.conftest import stop_gracefully as _stop_gracefully

pytestmark = pytest.mark.integration


# --- single worker ------------------------------------------------------------------

def test_submitted_job_runs_to_completion(engine: Engine, settings: Settings) -> None:
    with running_worker(settings), TestClient(create_app()) as api:
        job = api.post("/jobs", json={"job_type": "demo.echo", "payload": {"doc": 7}}).json()
        assert wait_until(lambda: _status(engine, job["id"]) == "COMPLETED", timeout=15)
        detail = api.get(f"/jobs/{job['id']}").json()

    assert detail["result"]["echo"] == {"doc": 7}
    assert detail["result"]["pid"] != os.getpid()  # ran in its own process
    assert detail["duration_ms"] is not None
    assert [a["outcome"] for a in detail["attempt_history"]] == ["SUCCEEDED"]
    assert [(e["from_status"], e["to_status"]) for e in detail["events"]] == [
        (None, "QUEUED"), ("QUEUED", "RUNNING"), ("RUNNING", "COMPLETED"),
    ]


def test_handler_error_on_last_attempt_is_dead_lettered(engine: Engine, settings: Settings) -> None:
    [job_id] = insert_jobs(engine, 1, job_type="demo.fail", payload={"message": "boom"}, max_attempts=1)
    with running_worker(settings, poll_interval_seconds=0.2):
        assert wait_until(lambda: _status(engine, job_id) == "DEAD", timeout=15)

    row = job_row(engine, job_id)
    assert row.last_error.startswith("RuntimeError: boom")
    assert [a.outcome for a in _attempts(engine, job_id)] == ["ERROR"]


def test_crashing_job_does_not_take_down_the_worker(engine: Engine, settings: Settings) -> None:
    [crash_id] = insert_jobs(engine, 1, job_type="demo.crash", priority=9, max_attempts=1)
    [after_id] = insert_jobs(engine, 1, job_type="demo.echo", priority=1)
    with running_worker(settings, concurrency=1, poll_interval_seconds=0.2):
        assert wait_until(lambda: _status(engine, after_id) == "COMPLETED", timeout=20)

    assert _status(engine, crash_id) == "DEAD"
    assert "exit code 13" in job_row(engine, crash_id).last_error


def test_doorbell_wakes_an_idle_worker_immediately(engine: Engine, settings: Settings) -> None:
    # Poll interval is 10 s, so finishing quickly proves the Redis signal worked.
    with running_worker(settings, poll_interval_seconds=10), TestClient(create_app()) as api:
        time.sleep(0.5)  # let the worker go idle and block on the doorbell
        job = api.post("/jobs", json={"job_type": "demo.echo"}).json()
        assert wait_until(lambda: _status(engine, job["id"]) != "QUEUED", timeout=3)

    row = job_row(engine, job["id"])
    assert (row.started_at - row.created_at).total_seconds() < 1.5


def test_worker_polls_when_redis_is_down(
    engine: Engine, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:1/0")
    get_settings.cache_clear()
    reset_clients()
    [job_id] = insert_jobs(engine, 1)
    with running_worker(settings, poll_interval_seconds=0.3):
        assert wait_until(lambda: _status(engine, job_id) == "COMPLETED", timeout=15)


def test_slots_run_jobs_in_parallel(engine: Engine, settings: Settings) -> None:
    ids = insert_jobs(engine, 4, job_type="demo.sleep", payload={"seconds": 1.5})
    started = time.monotonic()
    with running_worker(settings, concurrency=4, poll_interval_seconds=0.2):
        assert wait_until(lambda: all(_status(engine, i) == "COMPLETED" for i in ids), timeout=20)
    # Serially this would take >= 6 s.
    assert time.monotonic() - started < 5


def test_concurrency_limit_is_respected(engine: Engine, settings: Settings) -> None:
    insert_jobs(engine, 6, job_type="demo.sleep", payload={"seconds": 0.5})
    max_running = 0
    with running_worker(settings, concurrency=2, poll_interval_seconds=0.2):
        def done() -> bool:
            nonlocal max_running
            counts = status_counts(engine)
            max_running = max(max_running, counts.get("RUNNING", 0))
            return counts.get("COMPLETED", 0) == 6
        assert wait_until(done, timeout=30, interval=0.02)
    assert max_running == 2


# --- graceful shutdown --------------------------------------------------------------

def test_graceful_stop_lets_running_job_finish(engine: Engine, settings: Settings) -> None:
    [job_id] = insert_jobs(engine, 1, job_type="demo.sleep", payload={"seconds": 1.5})
    with running_worker(settings, poll_interval_seconds=0.2, shutdown_grace_seconds=20):
        assert wait_until(lambda: _status(engine, job_id) == "RUNNING", timeout=10)
        # leaving the block requests stop while the job is mid-flight
    assert _status(engine, job_id) == "COMPLETED"


def test_job_exceeding_grace_period_is_returned_to_queue(engine: Engine, settings: Settings) -> None:
    [job_id] = insert_jobs(engine, 1, job_type="demo.sleep", payload={"seconds": 60})
    stopped_at = 0.0
    with running_worker(settings, poll_interval_seconds=0.2, shutdown_grace_seconds=1):
        assert wait_until(lambda: _status(engine, job_id) == "RUNNING", timeout=10)
        stopped_at = time.monotonic()
    assert time.monotonic() - stopped_at < 10  # didn't wait for the 60 s job

    row = job_row(engine, job_id)
    assert row.status == "QUEUED" and row.lease_owner is None
    assert [a.outcome for a in _attempts(engine, job_id)] == ["CANCELLED"]


# --- real worker processes ------------------------------------------------------------


def test_three_worker_processes_share_work_without_duplicates(
    engine: Engine, tmp_path: Path
) -> None:
    ids = insert_jobs(engine, 150)
    workers = [_spawn_worker(tmp_path / f"worker{i}.log") for i in range(3)]
    try:
        assert wait_until(lambda: status_counts(engine).get("COMPLETED", 0) == 150,
                          timeout=120, interval=0.5), status_counts(engine)
    finally:
        codes = [_stop_gracefully(w) for w in workers]

    assert codes == [0, 0, 0]  # clean, graceful exits
    with engine.connect() as conn:
        per_job = conn.execute(text(
            "SELECT job_id, count(*) FROM job_attempts GROUP BY job_id"
        )).all()
        owners = conn.execute(text("SELECT DISTINCT worker_id FROM job_attempts")).scalars().all()
    assert len(per_job) == len(ids)
    assert all(n == 1 for _, n in per_job)  # every job executed exactly once
    assert len(owners) >= 2                 # the work really was shared


def test_signal_stops_worker_process_after_current_job(engine: Engine, tmp_path: Path) -> None:
    [job_id] = insert_jobs(engine, 1, job_type="demo.sleep", payload={"seconds": 3})
    proc = _spawn_worker(tmp_path / "worker.log", concurrency=1)
    try:
        assert wait_until(lambda: _status(engine, job_id) == "RUNNING", timeout=30)
        time.sleep(1)  # job process fully started (see the next test for the early case)
        code = _stop_gracefully(proc)
    finally:
        if proc.poll() is None:
            proc.kill()
    assert code == 0
    assert _status(engine, job_id) == "COMPLETED"
    log = (tmp_path / "worker.log").read_text(encoding="utf-8", errors="replace")
    assert "shutdown requested" in log and "worker stopped" in log


def test_job_killed_during_shutdown_is_requeued_not_failed(engine: Engine, settings: Settings) -> None:
    """Ctrl+C can kill a job process before it is ready to ignore the signal.

    Simulated deterministically: request shutdown, then kill the job process.
    """
    [job_id] = insert_jobs(engine, 1, job_type="demo.sleep", payload={"seconds": 60})
    with running_worker(settings, concurrency=1, poll_interval_seconds=0.2,
                        shutdown_grace_seconds=20) as worker:
        # RUNNING is committed a moment before the worker registers the process.
        assert wait_until(lambda: job_id in worker.running_job_ids, timeout=10)
        worker.request_stop()
        worker._slots[job_id].execution.process.kill()

    row = job_row(engine, job_id)
    assert row.status == "QUEUED"
    attempts = _attempts(engine, job_id)
    assert [a.outcome for a in attempts] == ["CANCELLED"]
    assert "interrupted by worker shutdown" in attempts[0].error
