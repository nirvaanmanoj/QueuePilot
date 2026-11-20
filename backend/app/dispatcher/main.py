"""The dispatcher: moves jobs forward in time and recovers crashed work.

Every DISPATCH_INTERVAL_SECONDS it:

  PROMOTE  PENDING jobs whose run_at has arrived, and RETRYING jobs whose
           backoff has elapsed  ->  QUEUED  (then rings the Redis doorbell)

  REAP     RUNNING jobs whose lease expired. The owner stopped renewing it:
           it crashed, was killed, lost its network, or froze. The attempt is
           recorded as LEASE_EXPIRED and the job goes through the normal retry
           decision (RETRYING with backoff, or DEAD if out of attempts).

Both steps lock rows with FOR UPDATE SKIP LOCKED, so running several
dispatchers at once is safe: each row is handled by exactly one of them.
No leader election is needed for correctness.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app import metrics
from app.config import Settings, get_settings
from app.db import get_redis, session_scope
from app.models import AttemptOutcome
from app.queue.backoff import backoff_seconds
from app.queue.claiming import fail_attempt, lock_expired_leases
from app.queue.signals import notify_jobs_available

log = logging.getLogger("queuepilot.dispatcher")

BATCH_SIZE = 500

_PROMOTE_SQL = text(
    """
    WITH due AS (
        SELECT id, status
          FROM jobs
         WHERE status IN ('PENDING', 'RETRYING') AND run_at <= now()
         ORDER BY run_at
         LIMIT :limit
           FOR UPDATE SKIP LOCKED
    ),
    promoted AS (
        UPDATE jobs AS j
           SET status = 'QUEUED'
          FROM due
         WHERE j.id = due.id
     RETURNING j.id, due.status AS previous
    ),
    events AS (
        INSERT INTO job_events (job_id, from_status, to_status, message)
        SELECT id, previous, 'QUEUED'::job_status,
               CASE previous WHEN 'RETRYING' THEN 'retry backoff elapsed'
                             ELSE 'scheduled time reached' END
          FROM promoted
    )
    SELECT count(*) FROM promoted
    """
)


def promote_due_jobs(session: Session, limit: int = BATCH_SIZE) -> int:
    return int(session.execute(_PROMOTE_SQL, {"limit": limit}).scalar_one())


def reap_expired_leases(session: Session, settings: Settings, limit: int = BATCH_SIZE) -> int:
    """Recover jobs whose worker stopped heartbeating. Returns how many."""
    reaped = 0
    for lease in lock_expired_leases(session, limit):
        new_status = fail_attempt(
            session, lease.id, lease.lease_token,
            f"lease expired: worker {lease.lease_owner} stopped renewing it (crashed, killed or stalled)",
            outcome=AttemptOutcome.LEASE_EXPIRED,
            retry_delay=backoff_seconds(lease.attempt, settings.backoff_base_seconds,
                                        settings.backoff_max_seconds),
        )
        if new_status is not None:
            reaped += 1
            log.warning(
                "recovered job with expired lease",
                extra={"job_id": str(lease.id), "previous_owner": lease.lease_owner,
                       "attempt": lease.attempt, "next_status": new_status.value},
            )
    return reaped


@dataclass(frozen=True)
class TickResult:
    promoted: int
    reaped: int


class Dispatcher:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self._stop = threading.Event()
        self._db_healthy = True

    def request_stop(self) -> None:
        self._stop.set()

    def tick(self) -> TickResult:
        """One pass. Loops while batches come back full, so a backlog clears fast."""
        with metrics.DISPATCH_TICK.time():
            result = self._tick()
        # Counted after the transactions committed, so they match the database.
        metrics.JOBS_RECOVERED.inc(result.reaped)
        metrics.JOBS_PROMOTED.inc(result.promoted)
        return result

    def _tick(self) -> TickResult:
        promoted = reaped = 0
        while True:
            with session_scope() as session:
                n = reap_expired_leases(session, self.settings)
            reaped += n
            if n < BATCH_SIZE:
                break
        while True:
            with session_scope() as session:
                n = promote_due_jobs(session)
            promoted += n
            if n < BATCH_SIZE:
                break
        if promoted:
            notify_jobs_available(get_redis(), promoted)
        return TickResult(promoted=promoted, reaped=reaped)

    def run(self) -> None:
        log.info("dispatcher started", extra={"interval_s": self.settings.dispatch_interval_seconds})
        try:
            while not self._stop.is_set():
                try:
                    result = self.tick()
                    if not self._db_healthy:
                        log.info("database reachable again")
                        self._db_healthy = True
                    if result.promoted or result.reaped:
                        log.info("dispatch tick",
                                 extra={"promoted": result.promoted, "reaped": result.reaped})
                except SQLAlchemyError as exc:
                    if self._db_healthy:
                        log.error("database unavailable", extra={"error": repr(exc)})
                        self._db_healthy = False
                self._stop.wait(self.settings.dispatch_interval_seconds)
        finally:
            log.info("dispatcher stopped")
