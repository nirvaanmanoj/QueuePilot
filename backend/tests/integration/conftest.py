"""Fixtures for tests against a real PostgreSQL + Redis."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.config import Settings
from app.db import get_redis
from app.dispatcher.main import Dispatcher
from app.queue.signals import wakeup_key
from app.worker.main import Worker

BACKEND_DIR = Path(__file__).resolve().parents[2]


def alembic_config(database_url: str) -> Config:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.attributes["database_url"] = database_url
    cfg.attributes["configure_logger"] = False
    return cfg


@pytest.fixture(scope="session")
def settings() -> Settings:
    s = Settings()  # type: ignore[call-arg]
    # Safety net: integration tests wipe tables, so never point them at real data.
    assert s.postgres_db.endswith("_test"), f"refusing to run against {s.postgres_db!r}"
    return s


@pytest.fixture(scope="session")
def engine(settings: Settings) -> Iterator[Engine]:
    eng = create_engine(settings.database_url, connect_args={"connect_timeout": 3})
    try:
        with eng.connect():
            pass
    except OperationalError as exc:
        pytest.skip(f"PostgreSQL not reachable ({exc.orig}); run scripts/services.ps1 start")
    # Fresh schema for the test session: exercises the real migration.
    cfg = alembic_config(settings.database_url)
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    yield eng
    eng.dispose()


@pytest.fixture(autouse=True)
def _clean_state(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE jobs, processed_documents RESTART IDENTITY CASCADE"))
    get_redis().delete(wakeup_key())


@pytest.fixture
def db(engine: Engine) -> Iterator[Session]:
    with Session(engine) as session:
        yield session
        session.rollback()


# --- helpers shared by worker/claiming tests -------------------------------------

def insert_jobs(
    engine: Engine,
    n: int,
    *,
    job_type: str = "demo.echo",
    payload: dict[str, Any] | None = None,
    priority: int = 5,
    status: str = "QUEUED",
    run_at_offset_seconds: float = 0,
    max_attempts: int = 5,
    timeout_seconds: int = 60,
) -> list[uuid.UUID]:
    """Fast bulk insert, bypassing the API. Returns ids in insertion order."""
    with engine.begin() as conn:
        rows = conn.execute(
            text(
                """
                INSERT INTO jobs (job_type, payload, priority, status, run_at, max_attempts, timeout_seconds)
                SELECT :job_type, CAST(:payload AS jsonb), :priority, CAST(:status AS job_status),
                       now() + make_interval(secs => :offset) + (g * interval '1 microsecond'),
                       :max_attempts, :timeout_seconds
                  FROM generate_series(1, :n) AS g
                 ORDER BY g
                RETURNING id
                """
            ),
            {
                "job_type": job_type, "payload": json.dumps(payload or {}), "priority": priority,
                "status": status, "offset": run_at_offset_seconds, "n": n,
                "max_attempts": max_attempts, "timeout_seconds": timeout_seconds,
            },
        ).scalars().all()
    return list(rows)


def job_row(engine: Engine, job_id: uuid.UUID) -> Any:
    with engine.connect() as conn:
        return conn.execute(text("SELECT * FROM jobs WHERE id = :id"), {"id": job_id}).one()


def status_counts(engine: Engine) -> dict[str, int]:
    with engine.connect() as conn:
        return dict(conn.execute(text("SELECT status, count(*) FROM jobs GROUP BY status")).all())


def wait_until(predicate: Callable[[], bool], timeout: float, interval: float = 0.05) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return predicate()


# --- running real components in tests ---------------------------------------------

# Fast timings so reliability scenarios finish in seconds, not minutes.
FAST = {
    "poll_interval_seconds": 0.2,
    "dispatch_interval_seconds": 0.2,
    "backoff_base_seconds": 0.2,
    "backoff_max_seconds": 1.0,
    "lease_seconds": 3,
}


@contextmanager
def running_worker(settings: Settings, **overrides: Any) -> Iterator[Worker]:
    """Run a Worker in a background thread for the duration of the block."""
    concurrency = overrides.pop("concurrency", 4)
    worker = Worker(settings.model_copy(update=overrides), concurrency=concurrency)
    thread = threading.Thread(target=worker.run, daemon=True)
    thread.start()
    try:
        yield worker
    finally:
        worker.request_stop()
        thread.join(timeout=60)
        assert not thread.is_alive(), "worker did not stop"


@contextmanager
def running_dispatcher(settings: Settings, **overrides: Any) -> Iterator[Dispatcher]:
    dispatcher = Dispatcher(settings.model_copy(update=overrides))
    thread = threading.Thread(target=dispatcher.run, daemon=True)
    thread.start()
    try:
        yield dispatcher
    finally:
        dispatcher.request_stop()
        thread.join(timeout=30)
        assert not thread.is_alive(), "dispatcher did not stop"


def spawn_worker(log_path: Path, concurrency: int = 4, **env_overrides: str) -> subprocess.Popen[bytes]:
    """Start a real worker process (`python -m app.worker`)."""
    env = {**os.environ, "POLL_INTERVAL_SECONDS": "0.5", "LOG_FORMAT": "json", **env_overrides}
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
    return subprocess.Popen(
        [sys.executable, "-m", "app.worker", "--concurrency", str(concurrency)],
        cwd=BACKEND_DIR, env=env, creationflags=flags,
        stdout=log_path.open("wb"), stderr=subprocess.STDOUT,
    )


def stop_gracefully(proc: subprocess.Popen[bytes], timeout: float = 60) -> int:
    if proc.poll() is None:
        proc.send_signal(signal.CTRL_BREAK_EVENT if os.name == "nt" else signal.SIGTERM)
    return proc.wait(timeout=timeout)


def attempts_of(engine: Engine, job_id: object) -> list[Any]:
    with engine.connect() as conn:
        return conn.execute(
            text("SELECT * FROM job_attempts WHERE job_id = :id ORDER BY attempt_number"), {"id": job_id}
        ).all()


def status_of(engine: Engine, job_id: object) -> str:
    return job_row(engine, job_id).status


def pid_alive(pid: int) -> bool:
    if os.name == "nt":
        import ctypes

        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
            return code.value == 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True
