"""Both executor modes behave the same; pool mode also reuses and heals processes."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from app.worker import executor as executor_module
from app.worker.executor import (
    Execution,
    ExecutionOutcome,
    ProcessPerJobExecutor,
    ProcessPool,
    make_executor,
)
from tests.integration.conftest import BACKEND_DIR, pid_alive


def ctx(job_type: str) -> dict[str, Any]:
    return {"job_id": "j", "job_type": job_type, "attempt": 1, "max_attempts": 1,
            "lease_token": 1, "worker_id": "w"}


def finish(execution: Execution, timeout: float = 30) -> ExecutionOutcome:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        outcome = execution.poll()
        if outcome is not None:
            return outcome
        time.sleep(0.01)
    execution.terminate()
    raise AssertionError("job did not finish")


def run(executor: ProcessPool | ProcessPerJobExecutor, job_type: str, payload: dict[str, Any]) -> ExecutionOutcome:
    return finish(executor.run(job_type, payload, ctx(job_type)))


@pytest.fixture(params=["process", "pool"])
def executor(request: pytest.FixtureRequest) -> Iterator[ProcessPool | ProcessPerJobExecutor]:
    ex = make_executor(request.param, size=2)
    yield ex
    ex.close()


@pytest.fixture
def pool() -> Iterator[ProcessPool]:
    p = ProcessPool(size=2)
    yield p
    p.close()


# --- identical behaviour in both modes ------------------------------------------------

def test_success_runs_outside_the_worker(executor: Any) -> None:
    out = run(executor, "demo.echo", {"a": 1})
    assert out.ok and out.result is not None
    assert out.result["echo"] == {"a": 1}
    assert out.result["pid"] != os.getpid()


def test_handler_error_is_reported(executor: Any) -> None:
    out = run(executor, "demo.fail", {"message": "boom"})
    assert not out.ok and not out.crashed and out.error and out.error.startswith("RuntimeError: boom")


def test_hard_crash_is_detected(executor: Any) -> None:
    out = run(executor, "demo.crash", {"exit_code": 7})
    assert out.crashed and "exit code 7" in (out.error or "")


def test_permanent_and_unknown_are_flagged(executor: Any) -> None:
    assert run(executor, "demo.sleep", {"seconds": -1}).permanent
    unknown = run(executor, "no.such.type", {})
    assert unknown.permanent and "no handler registered" in (unknown.error or "")


def test_terminate_stops_a_running_job(executor: Any) -> None:
    execution = executor.run("demo.sleep", {"seconds": 60}, ctx("demo.sleep"))
    time.sleep(0.5)
    assert execution.poll() is None
    execution.terminate()
    assert not execution.process.is_alive()


def test_executor_survives_failures_and_keeps_working(executor: Any) -> None:
    for job_type, payload in [("demo.crash", {}), ("demo.fail", {}), ("demo.echo", {"ok": 1})]:
        last = run(executor, job_type, payload)
    assert last.ok


# --- pool specifics ---------------------------------------------------------------------

def test_pool_starts_warm(pool: ProcessPool) -> None:
    assert len(pool.live_pids) == 2 and pool.spawned == 2


def test_pool_reuses_processes(pool: ProcessPool) -> None:
    pids = {run(pool, "demo.echo", {}).result["pid"] for _ in range(6)}  # type: ignore[index]
    assert pids <= set(pool.live_pids)
    assert pool.spawned == 2  # six jobs, no new processes


def test_pool_runs_jobs_in_parallel(pool: ProcessPool) -> None:
    """Two jobs in flight at the same moment, in two different processes.

    (Checked directly rather than by timing, which is flaky on a busy machine.)
    """
    a = pool.run("demo.sleep", {"seconds": 2}, ctx("demo.sleep"))
    b = pool.run("demo.sleep", {"seconds": 2}, ctx("demo.sleep"))
    time.sleep(0.5)
    assert a.poll() is None and b.poll() is None  # both still running...
    assert a.process.pid != b.process.pid          # ...in separate processes
    assert a.process.is_alive() and b.process.is_alive()
    assert finish(a).ok and finish(b).ok


def test_crashed_process_is_replaced(pool: ProcessPool) -> None:
    before = set(pool.live_pids)
    assert run(pool, "demo.crash", {}).crashed
    after = set(pool.live_pids)
    assert len(after) == 2 and after != before  # back to full strength, one new process
    assert run(pool, "demo.echo", {}).ok


def test_terminated_process_is_replaced(pool: ProcessPool) -> None:
    execution = pool.run("demo.sleep", {"seconds": 60}, ctx("demo.sleep"))
    victim = execution.process.pid
    time.sleep(0.3)
    execution.terminate()
    assert victim not in pool.live_pids and len(pool.live_pids) == 2
    assert run(pool, "demo.echo", {}).ok


def test_a_late_poll_after_terminate_is_harmless(pool: ProcessPool) -> None:
    execution = pool.run("demo.sleep", {"seconds": 60}, ctx("demo.sleep"))
    execution.terminate()
    assert execution.poll() is None
    assert len(pool.live_pids) == 2


def test_processes_are_recycled_after_max_jobs() -> None:
    p = ProcessPool(size=1, max_jobs_per_process=2)
    try:
        pids = [run(p, "demo.echo", {}).result["pid"] for _ in range(3)]  # type: ignore[index]
        assert pids[0] == pids[1] != pids[2]
        assert p.spawned == 2
    finally:
        p.close()


def test_close_stops_every_process() -> None:
    p = ProcessPool(size=3)
    pids = p.live_pids
    busy = p.run("demo.sleep", {"seconds": 60}, ctx("demo.sleep"))
    p.close()
    assert not busy.process.is_alive()
    assert all(not pid_alive(pid) for pid in pids)


def test_pool_processes_exit_if_the_worker_dies(tmp_path: Path) -> None:
    script = tmp_path / "doomed_worker.py"
    script.write_text(
        "import os, time\n"
        "from app.worker.executor import ProcessPool\n"
        "if __name__ == '__main__':\n"
        "    pool = ProcessPool(size=2)\n"
        "    time.sleep(2)\n"
        "    print(' '.join(map(str, pool.live_pids)), flush=True)\n"
        "    os._exit(1)  # crash without closing the pool\n"
    )
    out = subprocess.run([sys.executable, str(script)], cwd=BACKEND_DIR, capture_output=True, text=True,
                         timeout=60, env={**os.environ, "PYTHONPATH": str(BACKEND_DIR)})
    pids = [int(p) for p in out.stdout.split()]
    assert len(pids) == 2
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline and any(pid_alive(p) for p in pids):
        time.sleep(0.2)
    assert not any(pid_alive(p) for p in pids), "pool processes outlived their worker"


# --- the timeout clock starts when the job really starts ------------------------------

@pytest.mark.parametrize("mode", ["process", "pool"])
def test_slow_process_start_does_not_count_as_job_time(
    mode: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression: on a busy machine, process start-up used to eat the job's timeout."""
    monkeypatch.setenv(executor_module.STARTUP_DELAY_ENV, "2")  # every new process starts 2 s late
    ex = make_executor(mode, size=1)
    try:
        execution = ex.run("demo.echo", {}, ctx("demo.echo"))
        time.sleep(1)
        assert execution.poll() is None
        assert execution.elapsed == 0.0  # still starting: the job's clock hasn't begun
        out = finish(execution)
        assert out.ok
        assert execution.elapsed < 1.5  # only the handler's own run time counted
    finally:
        ex.close()


@pytest.mark.parametrize("mode", ["process", "pool"])
def test_a_process_that_never_starts_is_killed(mode: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(executor_module.STARTUP_DELAY_ENV, "30")
    monkeypatch.setattr(executor_module, "STARTUP_LIMIT_SECONDS", 1.0)
    ex = make_executor(mode, size=1)
    try:
        execution = ex.run("demo.echo", {}, ctx("demo.echo"))
        out = finish(execution, timeout=20)
        assert out.crashed and "did not start within" in (out.error or "")
        assert not execution.process.is_alive()
    finally:
        ex.close()
