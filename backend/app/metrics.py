"""Prometheus metrics.

Two kinds:

* Event counters / histograms, incremented in-process by whoever does the
  work (API requests, worker executions, dispatcher recoveries). Each process
  exposes its own; Prometheus scrapes each one and sums them.
  A counter resets to 0 when a process restarts; PromQL's rate()/increase()
  handle that, so a killed worker doesn't corrupt the graphs.

* State gauges (jobs per status, oldest queued job age, live workers), read
  from PostgreSQL/Redis at scrape time by the API's QueueStateCollector.
  They describe the whole system, not one process, so they live in exactly one
  place, and they are always consistent with the source of truth.

Label values are bounded (job types, outcomes, route *templates*), never ids:
an unbounded label (like job_id) would create a new time series per job and
eventually overwhelm Prometheus ("cardinality explosion").
"""

from __future__ import annotations

import logging
from collections.abc import Iterator

from prometheus_client import REGISTRY, Counter, Gauge, Histogram
from prometheus_client.core import GaugeMetricFamily
from prometheus_client.registry import Collector

log = logging.getLogger("queuepilot.metrics")

# --- API ------------------------------------------------------------------------------
HTTP_REQUESTS = Counter(
    "queuepilot_http_requests_total", "HTTP requests handled", ["method", "route", "status"]
)
HTTP_LATENCY = Histogram(
    "queuepilot_http_request_duration_seconds", "HTTP request latency", ["method", "route"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5),
)
JOBS_SUBMITTED = Counter("queuepilot_jobs_submitted_total", "Jobs created via the API", ["job_type"])
IDEMPOTENT_REPLAYS = Counter(
    "queuepilot_idempotent_replays_total", "Submissions answered with an existing job (duplicates)"
)

# --- worker ---------------------------------------------------------------------------
JOBS_CLAIMED = Counter("queuepilot_jobs_claimed_total", "Jobs claimed by this worker", ["job_type"])
JOBS_EXECUTED = Counter(
    "queuepilot_jobs_executed_total", "Finished job attempts on this worker", ["job_type", "outcome"]
)
JOB_DURATION = Histogram(
    "queuepilot_job_execution_seconds", "Wall-clock time of one attempt (process start to result)",
    ["job_type"], buckets=(0.1, 0.25, 0.5, 1, 2, 5, 10, 30, 60, 300),
)
JOBS_RUNNING = Gauge("queuepilot_worker_jobs_running", "Jobs currently executing on this worker")
LEASE_RENEWALS = Counter("queuepilot_lease_renewals_total", "Successful lease renewal rounds")
LEASES_LOST = Counter("queuepilot_leases_lost_total", "Jobs this worker lost ownership of mid-run")

# --- dispatcher -----------------------------------------------------------------------
JOBS_PROMOTED = Counter("queuepilot_jobs_promoted_total", "PENDING/RETRYING jobs moved to QUEUED")
JOBS_RECOVERED = Counter(
    "queuepilot_jobs_recovered_total", "RUNNING jobs recovered after their lease expired (worker died)"
)
DISPATCH_TICK = Histogram("queuepilot_dispatcher_tick_seconds", "Duration of one dispatcher pass")


class QueueStateCollector(Collector):
    """Gauges computed from PostgreSQL + Redis whenever Prometheus scrapes /metrics."""

    def collect(self) -> Iterator[GaugeMetricFamily]:
        from sqlalchemy import text

        from app.db import get_engine, get_redis
        from app.models import JobStatus
        from app.workers_registry import list_workers

        up = GaugeMetricFamily("queuepilot_database_up", "1 if the API could read job state")
        try:
            with get_engine().connect() as conn:
                counts = dict(conn.execute(text("SELECT status, count(*) FROM jobs GROUP BY status")).all())
                oldest = conn.execute(text(
                    "SELECT coalesce(EXTRACT(EPOCH FROM now() - min(run_at)), 0) "
                    "FROM jobs WHERE status = 'QUEUED'"
                )).scalar_one()
        except Exception as exc:  # a scrape must never fail because the DB is down
            log.warning("metrics: database unavailable", extra={"error": repr(exc)})
            up.add_metric([], 0)
            yield up
            return
        up.add_metric([], 1)
        yield up

        jobs = GaugeMetricFamily("queuepilot_jobs", "Jobs per status (from PostgreSQL)", labels=["status"])
        for status in JobStatus:
            jobs.add_metric([status.value], counts.get(status.value, 0))
        yield jobs

        yield GaugeMetricFamily(
            "queuepilot_oldest_queued_job_age_seconds",
            "How long the oldest ready job has been waiting (0 = queue empty). Best 'keeping up?' signal.",
            value=float(oldest),
        )

        try:
            alive = len(list_workers(get_redis()))
        except Exception:
            alive = -1  # unknown: Redis down
        yield GaugeMetricFamily(
            "queuepilot_workers_alive", "Workers with a fresh heartbeat in Redis (-1 = unknown)", value=alive
        )


_collector_registered = False


def register_state_collector() -> None:
    """Register once per process (the API calls this)."""
    global _collector_registered
    if not _collector_registered:
        REGISTRY.register(QueueStateCollector())
        _collector_registered = True
