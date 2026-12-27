"""The worker: claims jobs from PostgreSQL and runs them in child processes.

Loop:
  1. collect finished jobs; kill any that exceeded their timeout
  2. record outcomes (fenced by lease token); failures go through the retry
     decision (RETRYING with backoff / DEAD / FAILED)
  3. renew the leases of running jobs every LEASE_SECONDS / 3 (heartbeat);
     a job whose lease was taken away is stopped immediately
  4. if there are free slots, atomically claim that many jobs and start them
  5. if nothing happened, wait for the Redis doorbell (or poll timeout)

Shutdown (Ctrl+C, Ctrl+Break, SIGTERM): stop claiming, let running jobs
finish for up to SHUTDOWN_GRACE_SECONDS, then stop the rest and hand them
back to the queue so another worker picks them up.
"""

from __future__ import annotations

import logging
import os
import secrets
import socket
import threading
import time
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from multiprocessing.connection import wait as wait_for_processes

import redis
from sqlalchemy.exc import SQLAlchemyError

from app import metrics
from app.config import Settings, get_settings
from app.db import get_redis, session_scope
from app.handlers import JobContext
from app.handlers.catalog import is_expert
from app.models import AttemptOutcome
from app.queue.backoff import backoff_seconds
from app.queue.claiming import (
    ClaimedJob,
    claim_jobs,
    complete_job,
    fail_attempt,
    release_job,
    renew_leases,
)
from app.queue.signals import notify_jobs_available, wakeup_key
from app.roles import ROLE_LABELS
from app.worker.executor import Execution, ExecutionOutcome, make_executor
from app.workers_registry import WorkerInfo, publish_heartbeat, remove_heartbeat

log = logging.getLogger("queuepilot.worker")

# While jobs are running we also need to notice them finishing (and enforce
# timeouts), so idle waits are short; with nothing running we can wait the
# full poll interval.
_BUSY_WAIT_SECONDS = 0.2

# How often a worker announces itself in Redis; the key expires after 3 missed beats.
HEARTBEAT_SECONDS = 2.0


def make_worker_id() -> str:
    return f"{socket.gethostname()}-{os.getpid()}-{secrets.token_hex(2)}"


@dataclass
class _Slot:
    job: ClaimedJob
    execution: Execution
    outcome: ExecutionOutcome | None = field(default=None)


class Worker:
    def __init__(
        self,
        settings: Settings | None = None,
        *,
        concurrency: int | None = None,
        worker_id: str | None = None,
        roles: Sequence[str] | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.concurrency = concurrency or self.settings.worker_concurrency
        self.worker_id = worker_id or make_worker_id()
        self.roles = list(roles) if roles else None  # None = every role
        self._slots: dict[uuid.UUID, _Slot] = {}
        self._stop = threading.Event()
        self._redis_healthy = True
        self._db_healthy = True
        self._next_renewal = 0.0
        self._next_heartbeat = 0.0
        self._started_at = datetime.now(UTC).isoformat()

    # --- public ------------------------------------------------------------------

    def request_stop(self) -> None:
        """Ask the worker to shut down gracefully (safe from signal handlers/threads)."""
        self._stop.set()

    @property
    def running_job_ids(self) -> list[uuid.UUID]:
        return list(self._slots)

    def run(self) -> None:
        # Pool mode starts `concurrency` warm job processes here, once, instead
        # of one new process per job.
        self._executor = make_executor(
            self.settings.executor_mode, self.concurrency, self.settings.pool_max_jobs_per_process
        )
        log.info(
            "worker started",
            extra={"worker_id": self.worker_id, "concurrency": self.concurrency, "pid": os.getpid(),
                   "lease_seconds": self.settings.lease_seconds, "executor": self.settings.executor_mode},
        )
        try:
            while not self._stop.is_set():
                progressed = self._collect_finished()
                self._renew_leases_if_due()
                self._heartbeat_if_due()
                if not self._stop.is_set():
                    progressed = self._claim_and_start() or progressed
                if not progressed:
                    self._idle_wait()
            self._drain()
        finally:
            self._executor.close()
            try:
                remove_heartbeat(get_redis(), self.worker_id)
            except redis.RedisError:
                pass  # it will expire on its own
            log.info("worker stopped", extra={"worker_id": self.worker_id})

    # --- claiming ----------------------------------------------------------------

    def _claim_and_start(self) -> bool:
        free = self.concurrency - len(self._slots)
        if free <= 0:
            return False
        try:
            with session_scope() as session:
                jobs = claim_jobs(session, self.worker_id, free, self.settings.lease_seconds, self.roles)
            self._mark_db(True)
        except SQLAlchemyError as exc:
            self._mark_db(False, exc)
            self._stop.wait(self.settings.poll_interval_seconds)
            return False

        if jobs and not self._slots:
            # First job after idling: start the heartbeat clock from now.
            self._next_renewal = time.monotonic() + self.settings.lease_renew_interval_seconds
        for job in jobs:
            self._start(job)
        return bool(jobs)

    def _start(self, job: ClaimedJob) -> None:
        context = JobContext(
            job_id=str(job.id), job_type=job.job_type, attempt=job.attempt,
            max_attempts=job.max_attempts, lease_token=job.lease_token, worker_id=self.worker_id,
            expert=is_expert(job.job_type, self.roles),
        )
        log.info("job started", extra=self._log_extra(job))
        try:
            execution = self._executor.run(job.job_type, job.payload, context.to_dict())
        except Exception as exc:  # e.g. the OS refused to start a process
            log.exception("could not start job process", extra={"job_id": str(job.id)})
            outcome = ExecutionOutcome(ok=False, error=f"could not start job process: {exc!r}")
            self._record(job, outcome)
            return
        self._slots[job.id] = _Slot(job=job, execution=execution)
        metrics.JOBS_CLAIMED.labels(job.job_type).inc()
        metrics.JOBS_RUNNING.set(len(self._slots))

    # --- finishing ---------------------------------------------------------------

    def _collect_finished(self) -> bool:
        progressed = False
        for job_id, slot in list(self._slots.items()):
            if slot.outcome is None:
                slot.outcome = slot.execution.poll()
            if slot.outcome is None and slot.execution.elapsed > slot.job.timeout_seconds:
                slot.execution.terminate()
                slot.outcome = ExecutionOutcome(
                    ok=False, timed_out=True,
                    error=f"timed out after {slot.job.timeout_seconds}s (job process killed)",
                )
            if slot.outcome is None:
                continue
            # Keep the slot until the outcome is safely stored (DB may be down).
            if self._record(slot.job, slot.outcome, slot.execution.elapsed):
                del self._slots[job_id]
                metrics.JOBS_RUNNING.set(len(self._slots))
                progressed = True
        return progressed

    def _record(self, job: ClaimedJob, outcome: ExecutionOutcome, elapsed: float | None = None) -> bool:
        """Store the outcome. Returns False only if it must be retried later."""
        # Ctrl+C / Ctrl+Break reach every process in the console, including a job
        # process that is still starting up (before it can ignore them). A job
        # killed while we are shutting down didn't fail: it was interrupted, so
        # it goes back to the queue instead of counting as a failure.
        interrupted = outcome.crashed and self._stop.is_set()
        retry_delay = backoff_seconds(
            job.attempt, self.settings.backoff_base_seconds, self.settings.backoff_max_seconds
        )
        new_status = None
        try:
            with session_scope() as session:
                if outcome.ok:
                    stored = complete_job(session, job.id, job.lease_token, outcome.result or {})
                elif interrupted:
                    stored = release_job(session, job.id, job.lease_token,
                                         f"interrupted by worker shutdown ({outcome.error})")
                else:
                    new_status = fail_attempt(
                        session, job.id, job.lease_token, outcome.error or "unknown error",
                        outcome=AttemptOutcome.TIMEOUT if outcome.timed_out else AttemptOutcome.ERROR,
                        permanent=outcome.permanent,
                        retry_delay=retry_delay,
                    )
                    stored = new_status is not None
            self._mark_db(True)
        except SQLAlchemyError as exc:
            self._mark_db(False, exc)
            return False

        label = ("lease_lost" if not stored else "succeeded" if outcome.ok else "interrupted" if interrupted
                 else "timeout" if outcome.timed_out else "crashed" if outcome.crashed else "error")
        metrics.JOBS_EXECUTED.labels(job.job_type, label).inc()
        if elapsed is not None:
            metrics.JOB_DURATION.labels(job.job_type).observe(elapsed)

        extra = self._log_extra(job)
        if not stored:
            # Someone else owns this job now (lease expired and it was recovered).
            metrics.LEASES_LOST.inc()
            log.warning("lease lost; result discarded", extra=extra)
        elif outcome.ok:
            log.info("job completed", extra=extra)
        elif interrupted:
            log.warning("job interrupted by shutdown; returned to queue", extra=extra)
            notify_jobs_available(get_redis())
        else:
            log.warning(
                "job attempt failed",
                extra={**extra, "next_status": new_status.value if new_status else None,
                       "retry_in_s": round(retry_delay, 2) if new_status and new_status.value == "RETRYING" else None,
                       "timed_out": outcome.timed_out, "error": (outcome.error or "")[:300]},
            )
        return True

    # --- heartbeat -----------------------------------------------------------------

    def _renew_leases_if_due(self) -> None:
        if not self._slots or time.monotonic() < self._next_renewal:
            return
        self._next_renewal = time.monotonic() + self.settings.lease_renew_interval_seconds
        held = [(job_id, s.job.lease_token) for job_id, s in self._slots.items()]
        try:
            with session_scope() as session:
                still_mine = renew_leases(session, self.worker_id, held, self.settings.lease_seconds)
            self._mark_db(True)
        except SQLAlchemyError as exc:
            # Keep working; if the DB stays down the leases expire and the jobs
            # will be recovered and re-run elsewhere (at-least-once).
            self._mark_db(False, exc)
            return

        metrics.LEASE_RENEWALS.inc()
        for job_id in [j for j, _ in held if j not in still_mine]:
            slot = self._slots.pop(job_id)
            if slot.outcome is None:
                slot.execution.terminate()  # don't waste effort on a job we no longer own
            metrics.LEASES_LOST.inc()
            metrics.JOBS_EXECUTED.labels(slot.job.job_type, "lease_lost").inc()
            log.warning("lease lost; job stopped on this worker", extra=self._log_extra(slot.job))
        metrics.JOBS_RUNNING.set(len(self._slots))

    def _heartbeat_if_due(self) -> None:
        """Publish 'I'm alive, running these jobs' to Redis (visibility only)."""
        now = time.monotonic()
        if now < self._next_heartbeat:
            return
        self._next_heartbeat = now + HEARTBEAT_SECONDS
        info = WorkerInfo(
            worker_id=self.worker_id, hostname=socket.gethostname(), pid=os.getpid(),
            concurrency=self.concurrency, running=len(self._slots),
            running_job_ids=[str(j) for j in self._slots], started_at=self._started_at,
            last_seen=datetime.now(UTC).isoformat(),
            roles=self.roles or list(ROLE_LABELS),
        )
        try:
            publish_heartbeat(get_redis(), info, ttl_seconds=int(HEARTBEAT_SECONDS * 3))
        except redis.RedisError:
            pass  # visibility only; never affects job processing

    # --- waiting -----------------------------------------------------------------

    def _idle_wait(self) -> None:
        free = self.concurrency - len(self._slots)
        if free > 0:
            timeout = _BUSY_WAIT_SECONDS if self._slots else self.settings.poll_interval_seconds
            self._wait_for_doorbell(timeout)
        else:
            # All slots busy: sleep until a job process exits (or briefly).
            wait_for_processes([s.execution.sentinel for s in self._slots.values()],
                               timeout=_BUSY_WAIT_SECONDS)

    def _wait_for_doorbell(self, timeout: float) -> None:
        try:
            get_redis().blpop([wakeup_key()], timeout=timeout)
            if not self._redis_healthy:
                log.info("redis reachable again", extra={"worker_id": self.worker_id})
                self._redis_healthy = True
        except redis.RedisError as exc:
            if self._redis_healthy:
                log.warning(
                    "redis unavailable; falling back to polling",
                    extra={"worker_id": self.worker_id, "error": repr(exc)},
                )
                self._redis_healthy = False
            self._stop.wait(timeout)

    def _mark_db(self, ok: bool, exc: Exception | None = None) -> None:
        if ok and not self._db_healthy:
            log.info("database reachable again", extra={"worker_id": self.worker_id})
        elif not ok and self._db_healthy:
            log.error("database unavailable", extra={"worker_id": self.worker_id, "error": repr(exc)})
        self._db_healthy = ok

    def _log_extra(self, job: ClaimedJob) -> dict[str, object]:
        return {"job_id": str(job.id), "job_type": job.job_type, "attempt": job.attempt,
                "worker_id": self.worker_id}

    # --- shutdown ----------------------------------------------------------------

    def _drain(self) -> None:
        if self._slots:
            log.info(
                "draining in-flight jobs",
                extra={"worker_id": self.worker_id, "running": len(self._slots),
                       "grace_seconds": self.settings.shutdown_grace_seconds},
            )
        deadline = time.monotonic() + self.settings.shutdown_grace_seconds
        while self._slots and time.monotonic() < deadline:
            progressed = self._collect_finished()
            self._renew_leases_if_due()  # draining jobs still need their leases
            if not progressed and self._slots:
                wait_for_processes([s.execution.sentinel for s in self._slots.values()],
                                   timeout=_BUSY_WAIT_SECONDS)

        released = 0
        for job_id, slot in list(self._slots.items()):
            if slot.outcome is not None:  # finished but couldn't be stored; lease will expire
                continue
            slot.execution.terminate()
            try:
                with session_scope() as session:
                    if release_job(session, job_id, slot.job.lease_token,
                                   "worker shut down before the job finished"):
                        released += 1
            except SQLAlchemyError:
                log.exception("could not release job", extra={"job_id": str(job_id)})
            log.warning("job interrupted by shutdown; returned to queue", extra=self._log_extra(slot.job))
            metrics.JOBS_EXECUTED.labels(slot.job.job_type, "interrupted").inc()
            del self._slots[job_id]
        metrics.JOBS_RUNNING.set(len(self._slots))
        if released:
            notify_jobs_available(get_redis(), released)
