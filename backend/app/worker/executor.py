"""Run one job in its own child process.

Why a process per job instead of a thread?
  * A thread cannot be killed safely in Python; a process can. That is what
    makes real timeouts possible (Phase 5).
  * A handler that crashes the interpreter (segfault, os._exit, OOM kill)
    takes down only its own process; the worker survives and records it.
The cost is ~100-300 ms of process start-up per job, which is fine for
background jobs that take seconds. (A reusable process pool would be faster
but makes killing one stuck job much harder.)

This module must stay light: the child re-imports it on start-up.
"""

from __future__ import annotations

import json
import multiprocessing
import os
import signal
import threading
import time
import traceback
from dataclasses import dataclass
from multiprocessing.connection import Connection
from typing import Any

# "spawn" starts a fresh interpreter: identical behaviour on Windows and Linux,
# and no inherited database/Redis connections from the parent.
_CTX = multiprocessing.get_context("spawn")


@dataclass(frozen=True)
class ExecutionOutcome:
    ok: bool
    result: dict[str, Any] | None = None
    error: str | None = None
    permanent: bool = False  # True -> retrying cannot help
    crashed: bool = False    # process died without reporting back
    timed_out: bool = False  # killed for exceeding timeout_seconds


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


def _child_main(job_type: str, payload: dict[str, Any], context: dict[str, Any], conn: Connection) -> None:
    # Shutdown is the worker's decision: Ctrl+C / Ctrl+Break must not kill the
    # job directly, otherwise a graceful shutdown could not let it finish.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, signal.SIG_IGN)
    _exit_if_parent_dies()
    try:
        from app.handlers import JobContext, PermanentError, get_handler

        fn = get_handler(job_type)
        if fn is None:
            conn.send(("error", f"no handler registered for job type {job_type!r}", True))
            return
        try:
            result = fn(payload, JobContext(**context))
            if result is None:
                result = {}
            elif not isinstance(result, dict):
                result = {"value": result}
            json.dumps(result)  # must be storable as JSON
            conn.send(("ok", result))
        except PermanentError as exc:
            conn.send(("error", f"PermanentError: {exc}", True))
        except BaseException as exc:  # noqa: BLE001 - report *everything* to the worker
            tb = traceback.format_exc(limit=6)
            conn.send(("error", f"{type(exc).__name__}: {exc}\n{tb}", False))
    finally:
        conn.close()


class JobExecution:
    """Handle to a job running in a child process."""

    def __init__(self, job_type: str, payload: dict[str, Any], context: dict[str, Any]) -> None:
        reader, writer = _CTX.Pipe(duplex=False)
        self._reader = reader
        self.process = _CTX.Process(
            target=_child_main,
            args=(job_type, payload, context, writer),
            daemon=True,  # never outlive the worker
            name=f"job-{context.get('job_id', '?')}",
        )
        self.started_monotonic = time.monotonic()
        self.process.start()
        writer.close()  # parent keeps only the read end

    @property
    def sentinel(self) -> int:
        """Becomes ready when the process exits (for multiprocessing.connection.wait)."""
        return self.process.sentinel

    @property
    def elapsed(self) -> float:
        return time.monotonic() - self.started_monotonic

    def _pipe_state(self) -> bool | None:
        """True = a message is waiting, False = nothing yet, None = pipe closed.

        On Windows, polling a pipe whose writer died raises BrokenPipeError
        instead of returning True, so both cases are normalised here.
        """
        try:
            return self._reader.poll()
        except (BrokenPipeError, EOFError, OSError):
            return None

    def poll(self) -> ExecutionOutcome | None:
        """Non-blocking: the outcome if the job has finished, else None."""
        state = self._pipe_state()
        if state:
            try:
                message = self._reader.recv()
            except (EOFError, OSError):  # closed without a complete message
                message = None
            self.process.join(timeout=5)
            if message is None:
                return self._crash_outcome()
            if message[0] == "ok":
                return ExecutionOutcome(ok=True, result=message[1])
            return ExecutionOutcome(ok=False, error=message[1], permanent=message[2])

        if state is None:
            return self._crash_outcome()
        if not self.process.is_alive():
            # It may have sent its result just before exiting; check once more.
            if self._pipe_state():
                return self.poll()
            return self._crash_outcome()
        return None

    def _crash_outcome(self) -> ExecutionOutcome:
        self.process.join(timeout=5)
        return ExecutionOutcome(
            ok=False,
            crashed=True,
            error=f"job process exited unexpectedly (exit code {self.process.exitcode})",
        )

    def terminate(self) -> None:
        """Stop the child now (SIGTERM / TerminateProcess), escalating to kill."""
        if self.process.is_alive():
            self.process.terminate()
            self.process.join(timeout=5)
            if self.process.is_alive():
                self.process.kill()
                self.process.join(timeout=5)
        self._reader.close()
