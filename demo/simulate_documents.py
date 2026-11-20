"""QueuePilot document-processing simulation with a chaos monkey.

    backend\\.venv\\Scripts\\python.exe demo\\simulate_documents.py            # 500 docs
    backend\\.venv\\Scripts\\python.exe demo\\simulate_documents.py --documents 100 --no-chaos

What happens
  1. Starts a dispatcher and N worker processes (and the API if it isn't up).
  2. Submits the documents through the REST API, each with an Idempotency-Key.
  3. Duplicate storm: re-submits some documents (must create 0 new jobs) and
     reuses some keys with different content (must be rejected with 409).
  4. Chaos monkey: every few seconds hard-kills a random worker (whole process
     tree, no warning, like a power cut) and starts a replacement.
  5. Waits until every job is finished, then VERIFIES against PostgreSQL:
       * no job lost: every submitted document reached a final state
       * no duplicate jobs from duplicate submissions
       * no job recorded as succeeded twice
       * every completed job has exactly one stored result, and it matches
       * corrupt documents failed on their first error, without retries
     ...and reports retries, lease recoveries and duplicate executions that
     the idempotent handler absorbed. Exit code 1 if any check fails.
"""

from __future__ import annotations

import argparse
import os
import random
import signal
import subprocess
import sys
import threading
import time
import uuid
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

import httpx  # noqa: E402
from sqlalchemy import Engine, create_engine, text  # noqa: E402

from app.config import get_settings  # noqa: E402

TERMINAL = ("COMPLETED", "FAILED", "DEAD")
IS_WINDOWS = os.name == "nt"


@dataclass
class SimConfig:
    documents: int = 500
    workers: int = 3
    concurrency: int = 4
    duplicates: int = 50
    conflicts: int = 5
    corrupt_rate: float = 0.03
    transient_rate: float = 0.12
    crash_rate: float = 0.02
    crash_after_write_rate: float = 0.03
    slow_rate: float = 0.01
    chaos_interval: float = 5.0  # seconds between worker kills; 0 disables chaos
    max_attempts: int = 5
    timeout_seconds: int = 5
    lease_seconds: int = 4
    deadline_seconds: float = 600
    seed: int = 7
    api_url: str = "http://127.0.0.1:8000"
    log_dir: Path = field(default_factory=lambda: ROOT / ".tmp" / "simulation-logs")


@dataclass
class Report:
    run_id: str
    submitted: int = 0
    duplicate_replays: int = 0
    duplicate_unexpected: int = 0
    conflicts_rejected: int = 0
    conflicts_unexpected: int = 0
    jobs_in_db: int = 0
    by_status: dict[str, int] = field(default_factory=dict)
    attempts_by_outcome: dict[str, int] = field(default_factory=dict)
    workers_killed: int = 0
    documents_stored: int = 0
    duplicate_executions: int = 0  # extra runs absorbed by the idempotent upsert
    documents_run_more_than_once: int = 0
    elapsed_seconds: float = 0.0
    violations: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.violations


# --- process management -----------------------------------------------------------

class Cluster:
    """The dispatcher + worker processes the simulation runs against."""

    def __init__(self, cfg: SimConfig, run_id: str, log: Callable[[str], None]) -> None:
        self.cfg = cfg
        self.log = log
        self.log_dir = cfg.log_dir / run_id
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self.env = {
            **os.environ,
            "LOG_FORMAT": "text",
            "LEASE_SECONDS": str(cfg.lease_seconds),
            "POLL_INTERVAL_SECONDS": "0.5",
            "DISPATCH_INTERVAL_SECONDS": "0.5",
            "BACKOFF_BASE_SECONDS": "0.5",
            "BACKOFF_MAX_SECONDS": "4",
            "SHUTDOWN_GRACE_SECONDS": "15",
        }
        self.workers: dict[str, subprocess.Popen[bytes]] = {}
        self.others: list[subprocess.Popen[bytes]] = []
        self._next_worker = 1
        self.kills = 0
        # The chaos thread and stop() both touch `workers`. Without the lock (and
        # the stopping flag) chaos could start a replacement right after stop()
        # took its snapshot, leaving an orphan worker running after the run.
        self._lock = threading.Lock()
        self._stopping = False

    def _spawn(self, name: str, *args: str) -> subprocess.Popen[bytes]:
        flags = subprocess.CREATE_NEW_PROCESS_GROUP if IS_WINDOWS else 0
        return subprocess.Popen(
            [sys.executable, *args], cwd=BACKEND, env=self.env, creationflags=flags,
            start_new_session=not IS_WINDOWS,
            stdout=(self.log_dir / f"{name}.log").open("ab"), stderr=subprocess.STDOUT,
        )

    def start_api(self) -> None:
        port = httpx.URL(self.cfg.api_url).port or 8000
        self.others.append(self._spawn("api", "-m", "uvicorn", "app.api.main:app", "--port", str(port)))

    def start(self) -> None:
        self.others.append(self._spawn("dispatcher", "-m", "app.dispatcher"))
        for _ in range(self.cfg.workers):
            self.add_worker()

    def add_worker(self) -> str | None:
        with self._lock:
            if self._stopping:
                return None
            name = f"sim-worker-{self._next_worker}"
            self._next_worker += 1
            self.workers[name] = self._spawn(
                name, "-m", "app.worker", "--concurrency", str(self.cfg.concurrency), "--worker-id", name
            )
            return name

    def kill_random_worker(self, rng: random.Random) -> str | None:
        with self._lock:
            if self._stopping:
                return None
            alive = [n for n, p in self.workers.items() if p.poll() is None]
            if not alive:
                return None
            victim = rng.choice(alive)
            _kill_tree(self.workers.pop(victim))
            self.kills += 1
            return victim

    def stop(self) -> None:
        with self._lock:
            self._stopping = True  # from here on, chaos can neither kill nor spawn
            procs = [*self.workers.values(), *self.others]
        for p in procs:
            if p.poll() is None:
                p.send_signal(signal.CTRL_BREAK_EVENT if IS_WINDOWS else signal.SIGTERM)
        for p in procs:
            try:
                p.wait(timeout=30)
            except subprocess.TimeoutExpired:
                _kill_tree(p)


def _kill_tree(proc: subprocess.Popen[bytes]) -> None:
    """Abrupt kill of a process and its children: no cleanup runs at all."""
    if proc.poll() is not None:
        return
    if IS_WINDOWS:
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, check=False)
    else:
        os.killpg(proc.pid, signal.SIGKILL)
    proc.wait(timeout=10)


# --- the simulation -----------------------------------------------------------------

def _document_bodies(cfg: SimConfig, run_id: str) -> list[dict[str, Any]]:
    rng = random.Random(cfg.seed)
    simulate = {
        "seed": cfg.seed,
        "transient_rate": cfg.transient_rate,
        "crash_rate": cfg.crash_rate,
        "crash_after_write_rate": cfg.crash_after_write_rate,
        "slow_rate": cfg.slow_rate,
    }
    bodies = []
    for i in range(cfg.documents):
        payload: dict[str, Any] = {
            "document_id": f"{run_id}-doc-{i:04d}",
            "pages": rng.randint(1, 20),
            "simulate": simulate,
        }
        if rng.random() < cfg.corrupt_rate:
            payload["corrupt"] = True
        bodies.append({
            "job_type": "document.process",
            "payload": payload,
            "priority": rng.choice([3, 5, 5, 5, 7]),
            "max_attempts": cfg.max_attempts,
            "timeout_seconds": cfg.timeout_seconds,
        })
    return bodies


def _post(client: httpx.Client, body: dict[str, Any]) -> int:
    key = body["payload"]["document_id"]
    return client.post("/jobs", json=body, headers={"Idempotency-Key": key}).status_code


def _run_counts(engine: Engine, run_id: str) -> Counter[str]:
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT status, count(*) FROM jobs WHERE idempotency_key LIKE :p GROUP BY status"),
            {"p": f"{run_id}-%"},
        ).all()
    return Counter({status: n for status, n in rows})


def run_simulation(
    cfg: SimConfig,
    client: httpx.Client | None = None,
    log: Callable[[str], None] = print,
) -> Report:
    run_id = f"sim{uuid.uuid4().hex[:6]}"
    report = Report(run_id=run_id)
    rng = random.Random(cfg.seed)
    engine = create_engine(get_settings().database_url)
    own_client = client is None
    client = client or httpx.Client(base_url=cfg.api_url, timeout=30)
    cluster = Cluster(cfg, run_id, log)
    stop_chaos = threading.Event()
    chaos_thread: threading.Thread | None = None
    started = time.monotonic()

    try:
        # --- 1. infrastructure ---------------------------------------------------
        if not _api_up(client):
            if not own_client:
                raise RuntimeError("API not reachable")
            log("API not running; starting it ...")
            cluster.start_api()
            if not _wait(lambda: _api_up(client), 30):
                raise RuntimeError(f"API did not start; see {cluster.log_dir}")
        cluster.start()
        log(f"run {run_id}: {cfg.workers} workers x {cfg.concurrency} slots + dispatcher "
            f"(lease {cfg.lease_seconds}s). Logs: {cluster.log_dir}")

        # --- 2. submit -------------------------------------------------------------
        bodies = _document_bodies(cfg, run_id)
        with ThreadPoolExecutor(max_workers=16) as pool:
            codes = Counter(pool.map(lambda b: _post(client, b), bodies))
        report.submitted = codes[201]
        if codes[201] != len(bodies):
            report.violations.append(f"submission: expected {len(bodies)} x 201, got {dict(codes)}")
        log(f"submitted {report.submitted} documents "
            f"({sum('corrupt' in b['payload'] for b in bodies)} deliberately corrupt)")

        # --- 3. duplicate storm ----------------------------------------------------
        dupes = rng.sample(bodies, min(cfg.duplicates, len(bodies)))
        with ThreadPoolExecutor(max_workers=16) as pool:
            dupe_codes = Counter(pool.map(lambda b: _post(client, b), dupes))
        report.duplicate_replays = dupe_codes[200]
        report.duplicate_unexpected = sum(n for c, n in dupe_codes.items() if c != 200)
        for body in rng.sample(bodies, min(cfg.conflicts, len(bodies))):
            altered = {**body, "payload": {**body["payload"], "pages": body["payload"]["pages"] + 1}}
            if _post(client, altered) == 409:
                report.conflicts_rejected += 1
            else:
                report.conflicts_unexpected += 1
        log(f"duplicate storm: {report.duplicate_replays}/{len(dupes)} re-submissions replayed (no new job), "
            f"{report.conflicts_rejected}/{cfg.conflicts} key reuses with different content rejected (409)")

        # --- 4. chaos monkey -------------------------------------------------------
        def chaos() -> None:
            while not stop_chaos.wait(cfg.chaos_interval):
                victim = cluster.kill_random_worker(rng)
                if victim:
                    replacement = cluster.add_worker()
                    if replacement:
                        log(f"  CHAOS: killed {victim} (no warning), started {replacement}")

        if cfg.chaos_interval > 0:
            chaos_thread = threading.Thread(target=chaos, daemon=True)
            chaos_thread.start()

        # --- 5. wait for every job to finish ---------------------------------------
        last_print = 0.0
        while True:
            counts = _run_counts(engine, run_id)
            done = sum(counts[s] for s in TERMINAL)
            now = time.monotonic()
            if now - last_print >= 2 or done >= cfg.documents:
                last_print = now
                log(f"  t={now - started:5.1f}s  " + "  ".join(
                    f"{s.lower()} {counts[s]}" for s in
                    ("QUEUED", "RUNNING", "RETRYING", "COMPLETED", "FAILED", "DEAD")) +
                    f"  | killed {cluster.kills}")
            if done >= cfg.documents:
                break
            if now - started > cfg.deadline_seconds:
                report.violations.append(f"deadline: only {done}/{cfg.documents} jobs finished")
                break
            time.sleep(0.5)
    finally:
        stop_chaos.set()
        if chaos_thread is not None:
            chaos_thread.join(timeout=30)
        cluster.stop()
        leftovers = [p.pid for p in (*cluster.workers.values(), *cluster.others) if p.poll() is None]
        if leftovers:
            report.violations.append(f"processes still running after shutdown: {leftovers}")
        report.workers_killed = cluster.kills
        report.elapsed_seconds = time.monotonic() - started
        if own_client:
            client.close()

    _verify(engine, run_id, cfg, report)
    engine.dispose()
    return report


def _api_up(client: httpx.Client) -> bool:
    try:
        return client.get("/health/ready").status_code == 200
    except httpx.HTTPError:
        return False


def _wait(predicate: Callable[[], bool], timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.3)
    return False


# --- verification: the source of truth is PostgreSQL --------------------------------

def _verify(engine: Engine, run_id: str, cfg: SimConfig, r: Report) -> None:
    p = {"p": f"{run_id}-%"}
    with engine.connect() as c:
        def one(sql: str) -> Any:
            return c.execute(text(sql), p).scalar_one()

        r.jobs_in_db = one("SELECT count(*) FROM jobs WHERE idempotency_key LIKE :p")
        r.by_status = dict(_run_counts(engine, run_id))
        r.attempts_by_outcome = dict(c.execute(text(
            "SELECT a.outcome, count(*) FROM job_attempts a JOIN jobs j ON j.id = a.job_id "
            "WHERE j.idempotency_key LIKE :p AND a.outcome IS NOT NULL GROUP BY a.outcome"), p).all())
        r.documents_stored = one("SELECT count(*) FROM processed_documents WHERE document_id LIKE :p")
        r.duplicate_executions = one(
            "SELECT coalesce(sum(processing_count - 1), 0) FROM processed_documents WHERE document_id LIKE :p")
        r.documents_run_more_than_once = one(
            "SELECT count(*) FROM processed_documents WHERE document_id LIKE :p AND processing_count > 1")

        not_final = one("SELECT count(*) FROM jobs WHERE idempotency_key LIKE :p "
                        "AND status NOT IN ('COMPLETED','FAILED','DEAD')")
        succeeded_twice = one(
            "SELECT count(*) FROM (SELECT a.job_id FROM job_attempts a JOIN jobs j ON j.id = a.job_id "
            "WHERE j.idempotency_key LIKE :p AND a.outcome = 'SUCCEEDED' "
            "GROUP BY a.job_id HAVING count(*) > 1) x")
        result_mismatch = one(
            "SELECT count(*) FROM jobs j LEFT JOIN processed_documents d "
            "ON d.document_id = j.payload->>'document_id' "
            "WHERE j.idempotency_key LIKE :p AND j.status = 'COMPLETED' "
            "AND (d.document_id IS NULL OR d.checksum <> j.result->>'checksum')")
        # A corrupt document fails on its first handler ERROR and is never retried
        # after it. (It may still have earlier LEASE_EXPIRED attempts if chaos
        # killed the worker holding it before the handler could report.)
        corrupt_retried = one(
            "SELECT count(*) FROM jobs j WHERE j.idempotency_key LIKE :p AND (j.payload->>'corrupt')::bool "
            "AND NOT (j.status = 'FAILED' AND (SELECT count(*) FROM job_attempts a "
            "         WHERE a.job_id = j.id AND a.outcome = 'ERROR') = 1)")
        healthy_failed = one(
            "SELECT count(*) FROM jobs WHERE idempotency_key LIKE :p AND status = 'FAILED' "
            "AND (payload->>'corrupt') IS NULL")

    checks = [
        (r.jobs_in_db == cfg.documents,
         f"duplicate submissions created extra jobs: {r.jobs_in_db} jobs for {cfg.documents} documents"),
        (r.duplicate_unexpected == 0, f"{r.duplicate_unexpected} duplicate submissions were not replayed"),
        (r.conflicts_unexpected == 0, f"{r.conflicts_unexpected} conflicting key reuses were not rejected"),
        (not_final == 0, f"{not_final} jobs never reached a final state (LOST)"),
        (succeeded_twice == 0, f"{succeeded_twice} jobs recorded success more than once"),
        (result_mismatch == 0, f"{result_mismatch} completed jobs have a missing or mismatching stored result"),
        (corrupt_retried == 0, f"{corrupt_retried} corrupt documents were retried after their error"),
        (healthy_failed == 0, f"{healthy_failed} healthy documents ended FAILED"),
    ]
    r.violations.extend(msg for passed, msg in checks if not passed)


def format_report(r: Report) -> str:
    s, a = r.by_status, r.attempts_by_outcome
    total_attempts = sum(a.values())
    lines = [
        "",
        "=" * 64,
        f" QueuePilot simulation report   run {r.run_id}   ({r.elapsed_seconds:.1f}s)",
        "=" * 64,
        f" Documents submitted ............ {r.submitted}",
        f" Duplicate re-submissions ....... {r.duplicate_replays} replayed, 0 new jobs" if r.duplicate_unexpected == 0
        else f" Duplicate re-submissions ....... {r.duplicate_unexpected} NOT replayed",
        f" Conflicting key reuse .......... {r.conflicts_rejected} rejected with 409",
        f" Jobs in database ............... {r.jobs_in_db}",
        "",
        f" Completed ...................... {s.get('COMPLETED', 0)}",
        f" Failed (corrupt, not retried) .. {s.get('FAILED', 0)}",
        f" Dead-letter (retries exhausted)  {s.get('DEAD', 0)}",
        "",
        f" Attempts ....................... {total_attempts} "
        f"({total_attempts - r.jobs_in_db} more than one per job)",
        *(f"   {k.lower():<28} {v}" for k, v in sorted(a.items())),
        f" Workers hard-killed by chaos ... {r.workers_killed}",
        f" Jobs recovered via lease expiry  {a.get('LEASE_EXPIRED', 0)}",
        "",
        f" Documents stored ............... {r.documents_stored} (one row each)",
        f" Duplicate executions absorbed .. {r.duplicate_executions} "
        f"across {r.documents_run_more_than_once} documents (at-least-once, made harmless)",
        f" Throughput ..................... {s.get('COMPLETED', 0) / max(r.elapsed_seconds, 0.001):.1f} docs/s",
        "-" * 64,
    ]
    if r.ok:
        lines.append(" ALL CHECKS PASSED: no job lost, no duplicate jobs, no duplicate results")
    else:
        lines.append(" CHECKS FAILED:")
        lines.extend(f"   - {v}" for v in r.violations)
    lines.append("=" * 64)
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    d = SimConfig()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--documents", type=int, default=d.documents)
    ap.add_argument("--workers", type=int, default=d.workers)
    ap.add_argument("--concurrency", type=int, default=d.concurrency, help="slots per worker")
    ap.add_argument("--chaos-interval", type=float, default=d.chaos_interval, help="seconds between kills")
    ap.add_argument("--no-chaos", action="store_true", help="don't kill workers")
    ap.add_argument("--seed", type=int, default=d.seed)
    ap.add_argument("--api-url", default=d.api_url)
    args = ap.parse_args(argv)

    cfg = SimConfig(
        documents=args.documents, workers=args.workers, concurrency=args.concurrency,
        chaos_interval=0 if args.no_chaos else args.chaos_interval, seed=args.seed, api_url=args.api_url,
        duplicates=min(d.duplicates, args.documents), conflicts=min(d.conflicts, args.documents),
    )
    report = run_simulation(cfg)
    print(format_report(report))
    return 0 if report.ok else 1


if __name__ == "__main__":
    sys.exit(main())
