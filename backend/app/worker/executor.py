"""Run jobs in child processes, in one of two modes (EXECUTOR_MODE).

Why child processes at all, instead of threads?
  * A thread cannot be killed safely in Python; a process can. That is what
    makes real timeouts possible.
  * A handler that crashes the interpreter (segfault, os._exit, OOM kill)
    takes down only its own process; the worker survives and records it.

"process" mode: a brand-new process per job (JobExecution).
  Strongest isolation, but every job pays process start-up and re-imports
  every library: measured ~0.8 s of overhead per job on this machine.

"pool" mode (default): a small pool of long-lived processes (ProcessPool),
  one per worker slot, with libraries already loaded. A job is sent to an
  idle process over a pipe and the process stays alive for the next one.
  Safety is kept by REPLACING a process whenever anything is off:
    * timeout or lost lease -> that process is killed and replaced
    * crash (os._exit, segfault) -> detected, replaced
    * after `max_jobs_per_process` jobs -> retired and replaced (limits slow
      memory leaks and state left behind by handlers; like Celery's
      max-tasks-per-child)
  Trade-off: consecutive jobs share a process, so a handler that mutates
  global state could affect the next job. Recycling bounds that risk; use
  "process" mode where full isolation matters more than speed.

Both modes return a handle with the same interface (poll / sentinel /
elapsed / terminate / process), so the worker loop doesn't care which is used.

When does a job's timeout clock start?
  When the child reports ("started",), i.e. right before the handler runs, NOT
  when the job was handed over. Otherwise process start-up on a busy machine
  counts against the job: a replacement pool process still loading its
  libraries would make the next job "time out" before it even began, which
  then gets that process replaced too (a cascade; seen in a chaos run as 44
  false timeouts out of 45). A process that never manages to start within
  STARTUP_LIMIT_SECONDS is killed and the attempt reported as a crash, so a
  stuck start-up can't hold a job forever.

This module must stay light: child processes re-import it on start-up.
"""

from __future__ import annotations

import json
import multiprocessing
import os
import signal
import threading
import time
import traceback
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from multiprocessing.connection import Connection
from typing import Any, Protocol

# "spawn" starts a fresh interpreter: identical behaviour on Windows and Linux,
# and no inherited database/Redis connections from the parent.
_CTX = multiprocessing.get_context("spawn")

# A job process that hasn't begun the handler after this long is considered stuck.
STARTUP_LIMIT_SECONDS = 60.0
# Test aid: child processes sleep this many seconds before starting (simulates load).
STARTUP_DELAY_ENV = "QUEUEPILOT_TEST_STARTUP_DELAY"


@dataclass(frozen=True)
class ExecutionOutcome:
    ok: bool
    result: dict[str, Any] | None = None
    error: str | None = None
    permanent: bool = False  # True -> retrying cannot help
    crashed: bool = False    # process died without reporting back
    timed_out: bool = False  # killed for exceeding timeout_seconds


# --- code that runs inside the child processes --------------------------------------

def _exit_if_parent_dies() -> None:
    """Orphan guard: if the worker is killed abruptly (kill -9, Task Manager,
    power loss of its container), its job processes must not keep running
    unsupervised. Their jobs will be recovered via lease expiry and re-run,
    so an orphan would only duplicate work."""
    parent = multiprocessing.parent_process()
    if parent is None:
        return

    def watch() -> None:
        parent.join()  # returns when the parent process exits, for any reason
        os._exit(70)

    threading.Thread(target=watch, name="orphan-guard", daemon=True).start()


def _prepare_child() -> None:
    # Shutdown is the worker's decision: Ctrl+C / Ctrl+Break must not kill the
    # job directly, otherwise a graceful shutdown could not let it finish.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, signal.SIG_IGN)
    _exit_if_parent_dies()
    # Test aid: simulate a slow process start (e.g. a heavily loaded machine).
    delay = float(os.environ.get(STARTUP_DELAY_ENV, "0") or 0)
    if delay > 0:
        time.sleep(delay)


def _run_handler(
    job_type: str, payload: dict[str, Any], context: dict[str, Any], on_start: Callable[[], None]
) -> tuple[Any, ...]:
    """Run one job; never raises. Returns the message to send to the worker.

    `on_start` is called right before the handler itself runs, i.e. after any
    process start-up and imports, so the worker can start the job's timeout
    clock at that moment rather than when it handed the job over.
    """
    try:
        from app.handlers import JobContext, PermanentError, get_handler
        from app.handlers.catalog import basic_note

        fn = get_handler(job_type)
        if fn is None:
            return ("error", f"no handler registered for job type {job_type!r}", True)
        try:
            on_start()
            result = fn(payload, JobContext(**context))
            if result is None:
                result = {}
            elif not isinstance(result, dict):
                result = {"value": result}
            if not context.get("expert") and (note := basic_note(job_type)):
                result["note"] = note  # say so when a non-specialist did it
            json.dumps(result)  # must be storable as JSON
            return ("ok", result)
        except PermanentError as exc:
            return ("error", f"PermanentError: {exc}", True)
    except BaseException as exc:  # noqa: BLE001 - report *everything* to the worker
        tb = traceback.format_exc(limit=6)
        return ("error", f"{type(exc).__name__}: {exc}\n{tb}", False)


def _child_main(job_type: str, payload: dict[str, Any], context: dict[str, Any], conn: Connection) -> None:
    """Process mode: run exactly one job, report, exit."""
    _prepare_child()
    try:
        conn.send(_run_handler(job_type, payload, context, lambda: conn.send(("started",))))
    finally:
        conn.close()


def _pool_child_main(conn: Connection) -> None:
    """Pool mode: load the handlers once, then run jobs until told to stop."""
    _prepare_child()
    import app.handlers  # noqa: F401  (pay the import cost once, not per job)
    from app.config import get_settings

    get_settings()  # read .env / environment once, too

    while True:
        try:
            message = conn.recv()
        except (EOFError, OSError):  # the worker went away
            return
        if message[0] == "stop":
            return
        _, job_type, payload, context = message
        conn.send(_run_handler(job_type, payload, context, lambda: conn.send(("started",))))


# --- helpers used by the worker (parent) side ----------------------------------------

def _pipe_state(conn: Connection) -> bool | None:
    """True = a message is waiting, False = nothing yet, None = pipe closed.

    On Windows, polling a pipe whose other end died raises BrokenPipeError
    instead of returning True, so both cases are normalised here.
    """
    try:
        return conn.poll()
    except (BrokenPipeError, EOFError, OSError):
        return None


def _read_result(conn: Connection, on_started: Callable[[], None]) -> tuple[str, tuple[Any, ...] | None]:
    """Drain the pipe without blocking.

    Returns ("result", message), ("pending", None) or ("closed", None).
    A ("started",) message is consumed here and reported via `on_started`.
    """
    while True:
        state = _pipe_state(conn)
        if state is None:
            return "closed", None
        if not state:
            return "pending", None
        try:
            message = conn.recv()
        except (EOFError, OSError):
            return "closed", None
        if message[0] == "started":
            on_started()
            continue
        return "result", message


def _to_outcome(message: tuple[Any, ...]) -> ExecutionOutcome:
    if message[0] == "ok":
        return ExecutionOutcome(ok=True, result=message[1])
    return ExecutionOutcome(ok=False, error=message[1], permanent=message[2])


def _crash_outcome(process: Any) -> ExecutionOutcome:
    process.join(timeout=5)
    return ExecutionOutcome(
        ok=False, crashed=True,
        error=f"job process exited unexpectedly (exit code {process.exitcode})",
    )


def _startup_failed_outcome() -> ExecutionOutcome:
    return ExecutionOutcome(
        ok=False, crashed=True,
        error=f"job process did not start within {STARTUP_LIMIT_SECONDS:.0f}s (killed)",
    )


def _stop_process(process: Any) -> None:
    """Stop a child now (SIGTERM / TerminateProcess), escalating to kill."""
    if process.is_alive():
        process.terminate()
        process.join(timeout=5)
        if process.is_alive():
            process.kill()
            process.join(timeout=5)


class Execution(Protocol):
    """What the worker needs from a running job, whichever mode runs it."""

    process: Any

    @property
    def sentinel(self) -> Any: ...
    @property
    def elapsed(self) -> float: ...
    def poll(self) -> ExecutionOutcome | None: ...
    def terminate(self) -> None: ...


class _StartClock:
    """Timing shared by both handle types.

    `elapsed` is the time since the handler really started (0 until then);
    that is what the worker compares against the job's timeout.
    """

    def _start_clock(self) -> None:
        self.dispatched_monotonic = time.monotonic()
        self.started_monotonic: float | None = None

    def _mark_started(self) -> None:
        if self.started_monotonic is None:
            self.started_monotonic = time.monotonic()

    @property
    def started(self) -> bool:
        return self.started_monotonic is not None

    @property
    def elapsed(self) -> float:
        if self.started_monotonic is None:
            return 0.0
        return time.monotonic() - self.started_monotonic

    def _start_overdue(self) -> bool:
        return (self.started_monotonic is None
                and time.monotonic() - self.dispatched_monotonic > STARTUP_LIMIT_SECONDS)


# --- process mode ----------------------------------------------------------------------

class JobExecution(_StartClock):
    """Handle to a job running in its own, single-use child process."""

    def __init__(self, job_type: str, payload: dict[str, Any], context: dict[str, Any]) -> None:
        reader, writer = _CTX.Pipe(duplex=False)
        self._reader = reader
        self.process = _CTX.Process(
            target=_child_main,
            args=(job_type, payload, context, writer),
            daemon=True,  # never outlive the worker
            name=f"job-{context.get('job_id', '?')}",
        )
        self._start_clock()
        self.process.start()
        writer.close()  # parent keeps only the read end

    @property
    def sentinel(self) -> int:
        """Becomes ready when the process exits (for multiprocessing.connection.wait)."""
        return self.process.sentinel

    def poll(self) -> ExecutionOutcome | None:
        """Non-blocking: the outcome if the job has finished, else None."""
        status, message = _read_result(self._reader, self._mark_started)
        if status == "result":
            assert message is not None
            self.process.join(timeout=5)
            return _to_outcome(message)
        if status == "closed" or not self.process.is_alive():
            # It may have sent its result just before exiting; check once more.
            status, message = _read_result(self._reader, self._mark_started)
            if status == "result":
                assert message is not None
                return _to_outcome(message)
            return _crash_outcome(self.process)
        if self._start_overdue():
            _stop_process(self.process)
            return _startup_failed_outcome()
        return None

    def terminate(self) -> None:
        _stop_process(self.process)
        self._reader.close()


class ProcessPerJobExecutor:
    """EXECUTOR_MODE=process: a fresh process for every job."""

    def run(self, job_type: str, payload: dict[str, Any], context: dict[str, Any]) -> JobExecution:
        return JobExecution(job_type, payload, context)

    def close(self) -> None:
        pass


# --- pool mode -------------------------------------------------------------------------

class _PoolMember:
    """One long-lived child process and the pipe to talk to it."""

    def __init__(self, name: str) -> None:
        parent_end, child_end = _CTX.Pipe(duplex=True)
        self.conn = parent_end
        self.process = _CTX.Process(target=_pool_child_main, args=(child_end,), daemon=True, name=name)
        self.process.start()
        child_end.close()
        self.jobs_run = 0

    def is_alive(self) -> bool:
        return self.process.is_alive()

    def stop(self) -> None:
        """Ask it to exit after its current job (it is idle when this is called)."""
        try:
            self.conn.send(("stop",))
        except OSError:
            pass
        self.process.join(timeout=3)
        self.kill()

    def kill(self) -> None:
        _stop_process(self.process)
        try:
            self.conn.close()
        except OSError:
            pass


class PooledExecution(_StartClock):
    """Handle to a job running inside a pool process."""

    def __init__(self, pool: ProcessPool, member: _PoolMember,
                 job_type: str, payload: dict[str, Any], context: dict[str, Any]) -> None:
        self._pool = pool
        self._member = member
        self._finished = False
        self.process = member.process
        self._start_clock()
        try:
            member.conn.send(("run", job_type, payload, context))
        except OSError:
            pass  # the process died just before; poll() reports it as a crash

    @property
    def sentinel(self) -> Connection:
        """Becomes ready when a message arrives or the process dies."""
        return self._member.conn

    def poll(self) -> ExecutionOutcome | None:
        if self._finished:
            return None
        conn = self._member.conn
        status, message = _read_result(conn, self._mark_started)
        if status == "result":
            assert message is not None
            self._member.jobs_run += 1
            self._finish(reusable=True)
            return _to_outcome(message)
        if status == "closed" or not self.process.is_alive():
            status, message = _read_result(conn, self._mark_started)  # sent just before dying?
            if status == "result":
                assert message is not None
                self._finish(reusable=False)  # it's gone; the pool replaces it
                return _to_outcome(message)
            return self._crashed()
        if self._start_overdue():
            self._member.kill()
            self._finish(reusable=False)
            return _startup_failed_outcome()
        return None

    def terminate(self) -> None:
        """Timeout / lost lease / shutdown: kill this process; the pool replaces it."""
        if not self._finished:
            self._member.kill()
            self._finish(reusable=False)

    def _crashed(self) -> ExecutionOutcome:
        outcome = _crash_outcome(self.process)
        self._finish(reusable=False)
        return outcome

    def _finish(self, *, reusable: bool) -> None:
        if not self._finished:
            self._finished = True
            self._pool._release(self._member, reusable=reusable)


class ProcessPool:
    """EXECUTOR_MODE=pool: `size` warm processes, reused, replaced when unhealthy."""

    def __init__(self, size: int, max_jobs_per_process: int = 100) -> None:
        self.size = size
        self.max_jobs_per_process = max_jobs_per_process
        self._idle: deque[_PoolMember] = deque()
        self._busy: set[_PoolMember] = set()
        self._spawned = 0
        self._closed = False
        for _ in range(size):  # warm start: the first jobs don't pay start-up either
            self._idle.append(self._spawn())

    @property
    def spawned(self) -> int:
        """How many processes this pool has started in total (replacements included)."""
        return self._spawned

    @property
    def live_pids(self) -> list[int]:
        return [m.process.pid for m in (*self._idle, *self._busy) if m.is_alive()]

    def run(self, job_type: str, payload: dict[str, Any], context: dict[str, Any]) -> PooledExecution:
        if self._closed:
            raise RuntimeError("pool is closed")
        return PooledExecution(self, self._acquire(), job_type, payload, context)

    def close(self) -> None:
        """Stop every process (the worker calls this when it shuts down)."""
        self._closed = True
        for member in list(self._idle):
            member.stop()
        for member in list(self._busy):
            member.kill()
        self._idle.clear()
        self._busy.clear()

    def _spawn(self) -> _PoolMember:
        self._spawned += 1
        return _PoolMember(f"pool-{os.getpid()}-{self._spawned}")

    def _acquire(self) -> _PoolMember:
        while self._idle:
            member = self._idle.popleft()
            if member.is_alive():
                self._busy.add(member)
                return member
            member.kill()  # died while idle (e.g. killed externally)
        member = self._spawn()
        self._busy.add(member)
        return member

    def _release(self, member: _PoolMember, *, reusable: bool) -> None:
        self._busy.discard(member)
        if self._closed:
            member.kill()
            return
        if reusable and member.is_alive() and member.jobs_run < self.max_jobs_per_process:
            self._idle.append(member)
            return
        if reusable:
            member.stop()  # healthy but retired: let it exit cleanly
        else:
            member.kill()
        # Keep the pool warm so the next job doesn't pay process start-up.
        if len(self._idle) + len(self._busy) < self.size:
            self._idle.append(self._spawn())


def make_executor(mode: str, size: int, max_jobs_per_process: int = 100) -> ProcessPool | ProcessPerJobExecutor:
    if mode == "process":
        return ProcessPerJobExecutor()
    return ProcessPool(size, max_jobs_per_process)
