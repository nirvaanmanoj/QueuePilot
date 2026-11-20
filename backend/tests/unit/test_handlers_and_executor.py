"""Handler registry and child-process execution (no services needed)."""

from __future__ import annotations

import os
import time
from typing import Any

import pytest

from app.handlers import JobContext, PermanentError, get_handler, handler, registered_job_types, registry
from app.worker.executor import ExecutionOutcome, JobExecution

CTX = JobContext(job_id="j", job_type="demo.echo", attempt=1, max_attempts=3, lease_token=1, worker_id="w")


# --- registry -------------------------------------------------------------------

def test_builtin_demo_handlers_are_registered() -> None:
    assert {"demo.echo", "demo.sleep", "demo.fail", "demo.crash"} <= set(registered_job_types())


def test_unknown_job_type_has_no_handler() -> None:
    assert get_handler("does.not.exist") is None


def test_registering_a_different_function_under_the_same_name_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(registry, "_REGISTRY", dict(registry._REGISTRY))

    @handler("tmp.one")
    def first(payload: dict[str, Any], ctx: JobContext) -> None: ...

    handler("tmp.one")(first)  # same function again is fine (module re-import)
    with pytest.raises(ValueError, match="already registered"):
        @handler("tmp.one")
        def second(payload: dict[str, Any], ctx: JobContext) -> None: ...


def test_echo_returns_payload() -> None:
    fn = get_handler("demo.echo")
    assert fn is not None
    assert fn({"x": 1}, CTX)["echo"] == {"x": 1}


def test_sleep_rejects_bad_input_as_permanent() -> None:
    fn = get_handler("demo.sleep")
    assert fn is not None
    with pytest.raises(PermanentError):
        fn({"seconds": "soon"}, CTX)


# --- executor (real child processes) -----------------------------------------------

def _run(job_type: str, payload: dict[str, Any], timeout: float = 20) -> ExecutionOutcome:
    ex = JobExecution(job_type, payload, {**CTX.to_dict(), "job_type": job_type})
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        outcome = ex.poll()
        if outcome is not None:
            return outcome
        time.sleep(0.01)
    ex.terminate()
    raise AssertionError(f"{job_type} did not finish in {timeout}s")


def test_success_runs_in_a_separate_process() -> None:
    outcome = _run("demo.echo", {"a": 1})
    assert outcome.ok and outcome.result is not None
    assert outcome.result["echo"] == {"a": 1}
    assert outcome.result["pid"] != os.getpid()


def test_handler_exception_is_reported_with_message() -> None:
    outcome = _run("demo.fail", {"message": "boom"})
    assert not outcome.ok and not outcome.crashed and not outcome.permanent
    assert outcome.error is not None and outcome.error.startswith("RuntimeError: boom")


def test_hard_crash_is_detected_with_exit_code() -> None:
    outcome = _run("demo.crash", {"exit_code": 7})
    assert not outcome.ok and outcome.crashed
    assert "exit code 7" in (outcome.error or "")


def test_permanent_error_is_flagged() -> None:
    outcome = _run("demo.sleep", {"seconds": -5})
    assert not outcome.ok and outcome.permanent


def test_unknown_handler_in_child_is_permanent() -> None:
    outcome = _run("no.such.type", {})
    assert not outcome.ok and outcome.permanent
    assert "no handler registered" in (outcome.error or "")


def test_terminate_stops_a_running_job() -> None:
    ex = JobExecution("demo.sleep", {"seconds": 60}, {**CTX.to_dict(), "job_type": "demo.sleep"})
    time.sleep(0.5)
    assert ex.poll() is None  # still running
    started = time.monotonic()
    ex.terminate()
    assert not ex.process.is_alive()
    assert time.monotonic() - started < 6
