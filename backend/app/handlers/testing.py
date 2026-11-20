"""Small handlers used to exercise and demonstrate the job machinery."""

from __future__ import annotations

import os
import time
from typing import Any

from app.handlers.registry import JobContext, PermanentError, handler


@handler("demo.echo")
def echo(payload: dict[str, Any], ctx: JobContext) -> dict[str, Any]:
    """Return the payload. `pid` shows the job ran in its own process."""
    return {"echo": payload, "pid": os.getpid(), "attempt": ctx.attempt}


@handler("demo.sleep")
def sleep(payload: dict[str, Any], ctx: JobContext) -> dict[str, Any]:
    """Simulate slow work: {"seconds": 2.5}."""
    seconds = payload.get("seconds", 1)
    if not isinstance(seconds, (int, float)) or not 0 <= seconds <= 3600:
        raise PermanentError("payload.seconds must be a number between 0 and 3600")
    time.sleep(seconds)
    return {"slept": seconds}


@handler("demo.fail")
def fail(payload: dict[str, Any], ctx: JobContext) -> dict[str, Any]:
    """Always raise: {"message": "..."}."""
    raise RuntimeError(payload.get("message", "intentional failure"))


@handler("demo.flaky")
def flaky(payload: dict[str, Any], ctx: JobContext) -> dict[str, Any]:
    """Fail the first `fail_times` attempts, then succeed: {"fail_times": 2}.

    Deterministic (based on the attempt number), so retries are demonstrable.
    """
    fail_times = int(payload.get("fail_times", 1))
    if ctx.attempt <= fail_times:
        raise ConnectionError(f"simulated transient failure on attempt {ctx.attempt}")
    return {"succeeded_on_attempt": ctx.attempt}


@handler("demo.crash")
def crash(payload: dict[str, Any], ctx: JobContext) -> dict[str, Any]:
    """Kill the job process abruptly, like a segfault or OOM kill."""
    os._exit(int(payload.get("exit_code", 13)))
