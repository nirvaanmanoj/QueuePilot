"""Phase 5: retries, timeouts, leases and crash recovery, end to end.

Each test is a failure scenario from the design: it breaks something on
purpose and checks the system heals itself without losing or duplicating
completed work.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.config import Settings
from app.dispatcher.main import promote_due_jobs, reap_expired_leases
from app.queue.claiming import claim_jobs, complete_job
from tests.integration.conftest import (
    BACKEND_DIR,
    FAST,
    attempts_of,
    insert_jobs,
    job_row,
    pid_alive,
    running_dispatcher,
    running_worker,
    spawn_worker,
    status_counts,
    status_of,
    wait_until,
)

pytestmark = pytest.mark.integration

FAST_ENV = {"LEASE_SECONDS": "3", "POLL_INTERVAL_SECONDS": "0.3",
            "BACKOFF_BASE_SECONDS": "0.2", "BACKOFF_MAX_SECONDS": "1"}


def _outcomes(engine: Engine, job_id: object) -> list[str | None]:
    return [a.outcome for a in attempts_of(engine, job_id)]


# --- retries ------------------------------------------------------------------------

def test_flaky_job_is_retried_until_it_succeeds(engine: Engine, settings: Settings) -> None:
    [job_id] = insert_jobs(engine, 1, job_type="demo.flaky", payload={"fail_times": 2}, max_attempts=5)
    with running_dispatcher(settings, **FAST), running_worker(settings, **FAST):
        assert wait_until(lambda: status_of(engine, job_id) == "COMPLETED", timeout=30)

    assert _outcomes(engine, job_id) == ["ERROR", "ERROR", "SUCCEEDED"]
    assert job_row(engine, job_id).result == {"succeeded_on_attempt": 3}
    with engine.connect() as conn:
        path = [tuple(r) for r in conn.execute(text(
            "SELECT from_status, to_status FROM job_events WHERE job_id = :id ORDER BY id"), {"id": job_id})]
    assert path == [
        ("QUEUED", "RUNNING"), ("RUNNING", "RETRYING"), ("RETRYING", "QUEUED"),
        ("QUEUED", "RUNNING"), ("RUNNING", "RETRYING"), ("RETRYING", "QUEUED"),
        ("QUEUED", "RUNNING"), ("RUNNING", "COMPLETED"),
    ]
    # Backoff really waited between attempts (min = base * 0.5 = 0.1 s).
    a1, a2, _ = attempts_of(engine, job_id)
    assert (a2.started_at - a1.finished_at).total_seconds() >= 0.1


def test_exhausted_retries_end_in_dead_letter(engine: Engine, settings: Settings) -> None:
    [job_id] = insert_jobs(engine, 1, job_type="demo.fail", payload={"message": "always"}, max_attempts=3)
    with running_dispatcher(settings, **FAST), running_worker(settings, **FAST):
        assert wait_until(lambda: status_of(engine, job_id) == "DEAD", timeout=30)

    row = job_row(engine, job_id)
    assert row.attempts == 3 and row.dead_lettered_at is not None
    assert _outcomes(engine, job_id) == ["ERROR", "ERROR", "ERROR"]


def test_permanent_error_is_failed_without_retry(engine: Engine, settings: Settings) -> None:
    [job_id] = insert_jobs(engine, 1, job_type="demo.sleep", payload={"seconds": "soon"}, max_attempts=5)
    with running_dispatcher(settings, **FAST), running_worker(settings, **FAST):
        assert wait_until(lambda: status_of(engine, job_id) == "FAILED", timeout=20)
        time.sleep(1)  # give it a chance to (wrongly) retry
    assert _outcomes(engine, job_id) == ["ERROR"]
    assert job_row(engine, job_id).dead_lettered_at is None


# --- timeouts -----------------------------------------------------------------------

def test_timed_out_job_is_killed_and_retried(engine: Engine, settings: Settings) -> None:
    [job_id] = insert_jobs(engine, 1, job_type="demo.sleep", payload={"seconds": 30},
                           timeout_seconds=1, max_attempts=2)
    started = time.monotonic()
    with running_dispatcher(settings, **FAST), running_worker(settings, **FAST):
        assert wait_until(lambda: status_of(engine, job_id) == "DEAD", timeout=30)

    assert time.monotonic() - started < 15  # didn't wait for the 30 s sleeps
    attempts = attempts_of(engine, job_id)
    assert [a.outcome for a in attempts] == ["TIMEOUT", "TIMEOUT"]
    assert all("timed out after 1s" in a.error for a in attempts)


# --- leases -------------------------------------------------------------------------

def test_lease_renewal_keeps_a_long_job_alive(engine: Engine, settings: Settings) -> None:
    """A 7 s job with a 3 s lease must never be reaped: the heartbeat renews it."""
    [job_id] = insert_jobs(engine, 1, job_type="demo.sleep", payload={"seconds": 7})
    with running_dispatcher(settings, **FAST), running_worker(settings, **FAST):
        assert wait_until(lambda: status_of(engine, job_id) == "COMPLETED", timeout=30)
    assert _outcomes(engine, job_id) == ["SUCCEEDED"]


def test_expired_lease_is_recovered_and_job_completed(engine: Engine, settings: Settings) -> None:
    """A worker claims a job, then vanishes without ever renewing."""
    [job_id] = insert_jobs(engine, 1)
    with Session(engine) as s, s.begin():
        [ghost] = claim_jobs(s, "ghost-worker", 1, lease_seconds=3)

    with running_dispatcher(settings, **FAST), running_worker(settings, **FAST):
        assert wait_until(lambda: status_of(engine, job_id) == "COMPLETED", timeout=30)

    first, second = attempts_of(engine, job_id)
    assert first.outcome == "LEASE_EXPIRED" and "ghost-worker" in first.error
    assert second.outcome == "SUCCEEDED" and second.worker_id != "ghost-worker"
    assert second.lease_token == ghost.lease_token + 1


def test_zombie_worker_cannot_overwrite_recovered_job(engine: Engine, settings: Settings) -> None:
    """The ghost comes back after its job was recovered and finished elsewhere."""
    [job_id] = insert_jobs(engine, 1, payload={"real": True})
    with Session(engine) as s, s.begin():
        [ghost] = claim_jobs(s, "zombie", 1, lease_seconds=3)
    with running_dispatcher(settings, **FAST), running_worker(settings, **FAST):
        assert wait_until(lambda: status_of(engine, job_id) == "COMPLETED", timeout=30)
    good_result = job_row(engine, job_id).result

    with Session(engine) as s, s.begin():
        assert complete_job(s, job_id, ghost.lease_token, {"stale": "zombie result"}) is False

    assert job_row(engine, job_id).result == good_result  # fencing held


def test_worker_stops_a_job_whose_lease_was_taken(engine: Engine, settings: Settings) -> None:
    [job_id] = insert_jobs(engine, 1, job_type="demo.sleep", payload={"seconds": 60})
    with running_worker(settings, **FAST) as worker:
        assert wait_until(lambda: job_id in worker.running_job_ids, timeout=10)
        process = worker._slots[job_id].execution.process
        with engine.begin() as conn:  # someone else took the job over
            conn.execute(text("UPDATE jobs SET lease_token = lease_token + 1 WHERE id = :id"), {"id": job_id})
        # Renewal runs every lease/3 = 1 s; the worker must notice and stop the job.
        assert wait_until(lambda: job_id not in worker.running_job_ids, timeout=5)
        assert wait_until(lambda: not process.is_alive(), timeout=5)


# --- crashes ------------------------------------------------------------------------

def test_hard_killed_worker_job_is_finished_by_another(
    engine: Engine, settings: Settings, tmp_path: Path
) -> None:
    [job_id] = insert_jobs(engine, 1, job_type="demo.sleep", payload={"seconds": 3})
    doomed = spawn_worker(tmp_path / "doomed.log", concurrency=1, **FAST_ENV)
    try:
        assert wait_until(lambda: status_of(engine, job_id) == "RUNNING", timeout=30)
        doomed_id = job_row(engine, job_id).lease_owner
        doomed.kill()  # no cleanup, no goodbye: like a power cut or kill -9
        doomed.wait(timeout=10)
    finally:
        if doomed.poll() is None:
            doomed.kill()

    with running_dispatcher(settings, **FAST), running_worker(settings, **FAST):
        assert wait_until(lambda: status_of(engine, job_id) == "COMPLETED", timeout=40)

    first, second = attempts_of(engine, job_id)
    assert (first.worker_id, first.outcome) == (doomed_id, "LEASE_EXPIRED")
    assert second.outcome == "SUCCEEDED" and second.worker_id != doomed_id


def test_orphaned_job_process_exits_when_its_worker_dies(tmp_path: Path) -> None:
    script = tmp_path / "doomed_parent.py"
    script.write_text(
        "import os, sys, time\n"
        "from app.worker.executor import JobExecution\n"
        "if __name__ == '__main__':\n"
        "    ctx = dict(job_id='j', job_type='demo.sleep', attempt=1, max_attempts=1, lease_token=1, worker_id='w')\n"
        "    ex = JobExecution('demo.sleep', {'seconds': 60}, ctx)\n"
        "    time.sleep(1.5)\n"
        "    print(ex.process.pid, flush=True)\n"
        "    os._exit(1)  # crash without cleaning up children\n"
    )
    env = {**os.environ, "PYTHONPATH": str(BACKEND_DIR)}
    out = subprocess.run([sys.executable, str(script)], cwd=BACKEND_DIR, env=env,
                         capture_output=True, text=True, timeout=60)
    child_pid = int(out.stdout.strip())

    assert wait_until(lambda: not pid_alive(child_pid), timeout=10), "orphan job process kept running"


def test_all_workers_killed_mid_run_then_restarted(
    engine: Engine, settings: Settings, tmp_path: Path
) -> None:
    ids = insert_jobs(engine, 40, job_type="demo.sleep", payload={"seconds": 0.5})
    first_gen = [spawn_worker(tmp_path / f"gen1-{i}.log", concurrency=3, **FAST_ENV) for i in range(2)]
    try:
        assert wait_until(lambda: status_counts(engine).get("COMPLETED", 0) >= 10, timeout=60)
        for w in first_gen:
            w.kill()
        for w in first_gen:
            w.wait(timeout=10)
    finally:
        for w in first_gen:
            if w.poll() is None:
                w.kill()
    stranded = status_counts(engine).get("RUNNING", 0)

    with running_dispatcher(settings, **FAST), running_worker(settings, **FAST), \
            running_worker(settings, **FAST):
        assert wait_until(lambda: status_counts(engine).get("COMPLETED", 0) == 40,
                          timeout=90), status_counts(engine)

    with engine.connect() as conn:
        succeeded_twice = conn.execute(text(
            "SELECT count(*) FROM (SELECT job_id FROM job_attempts WHERE outcome = 'SUCCEEDED' "
            "GROUP BY job_id HAVING count(*) > 1) x")).scalar_one()
        recovered = conn.execute(text(
            "SELECT count(*) FROM job_attempts WHERE outcome = 'LEASE_EXPIRED'")).scalar_one()
    assert len(ids) == 40
    assert stranded > 0, "the kill should have caught jobs mid-flight"
    assert recovered == stranded       # every stranded job was recovered by the reaper
    assert succeeded_twice == 0        # no job's completion was recorded twice


# --- dispatcher ---------------------------------------------------------------------

def test_scheduled_job_is_promoted_when_due(engine: Engine) -> None:
    [job_id] = insert_jobs(engine, 1, status="PENDING", run_at_offset_seconds=1)
    with Session(engine) as s, s.begin():
        assert promote_due_jobs(s) == 0
    time.sleep(1.2)
    with Session(engine) as s, s.begin():
        assert promote_due_jobs(s) == 1
    assert status_of(engine, job_id) == "QUEUED"


def _race(n_threads: int, fn) -> list[int]:  # type: ignore[no-untyped-def]
    barrier = threading.Barrier(n_threads)
    results: list[int] = []
    lock = threading.Lock()

    def run() -> None:
        barrier.wait()
        total = 0
        while (n := fn()) > 0:
            total += n
        with lock:
            results.append(total)

    threads = [threading.Thread(target=run) for _ in range(n_threads)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    return results


def test_concurrent_dispatchers_promote_each_job_once(engine: Engine) -> None:
    insert_jobs(engine, 600, status="RETRYING", run_at_offset_seconds=-1)

    def promote() -> int:
        with Session(engine) as s, s.begin():
            return promote_due_jobs(s, limit=50)

    results = _race(4, promote)
    assert sum(results) == 600
    with engine.connect() as conn:
        events = conn.execute(text("SELECT count(*) FROM job_events WHERE to_status = 'QUEUED'")).scalar_one()
    assert events == 600  # no job promoted twice


def test_concurrent_reapers_recover_each_job_once(engine: Engine, settings: Settings) -> None:
    insert_jobs(engine, 200)
    with Session(engine) as s, s.begin():
        claim_jobs(s, "dead-worker", 200, lease_seconds=0.05)
    time.sleep(0.2)  # all leases now expired

    def reap() -> int:
        with Session(engine) as s, s.begin():
            return reap_expired_leases(s, settings, limit=20)

    results = _race(4, reap)
    assert sum(results) == 200
    assert status_counts(engine) == {"RETRYING": 200}
    with engine.connect() as conn:
        assert conn.execute(text(
            "SELECT count(*) FROM job_attempts WHERE outcome = 'LEASE_EXPIRED'")).scalar_one() == 200


@pytest.mark.parametrize("mode", ["pool", "process"])
def test_slow_process_start_does_not_cause_false_timeouts(
    engine: Engine, settings: Settings, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    """Regression for the chaos-run finding (44 of 45 timeouts were false):
    a job whose process takes 3 s to start must not time out with a 1 s timeout."""
    from app.worker import executor as executor_module

    monkeypatch.setenv(executor_module.STARTUP_DELAY_ENV, "3")
    ids = insert_jobs(engine, 3, job_type="demo.echo", timeout_seconds=1)
    with running_dispatcher(settings, **FAST), \
            running_worker(settings, **FAST, executor_mode=mode, concurrency=3):
        assert wait_until(lambda: all(status_of(engine, i) == "COMPLETED" for i in ids), timeout=60)
    for job_id in ids:
        assert [a.outcome for a in attempts_of(engine, job_id)] == ["SUCCEEDED"]
