"""Phase 8: the idempotent document handler and a scaled-down chaos simulation."""

from __future__ import annotations

import sys
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.api.main import create_app
from app.handlers.documents import analyze, process_document
from app.handlers.registry import JobContext
from tests.integration.conftest import BACKEND_DIR

sys.path.insert(0, str(BACKEND_DIR.parent / "demo"))
from simulate_documents import SimConfig, format_report, run_simulation  # noqa: E402

pytestmark = pytest.mark.integration


def _ctx(attempt: int = 1) -> JobContext:
    return JobContext(job_id=str(uuid.uuid4()), job_type="document.process", attempt=attempt,
                      max_attempts=5, lease_token=attempt, worker_id="test")


def test_running_a_document_twice_stores_it_once(engine: Engine) -> None:
    """The at-least-once guarantee made harmless: a re-run updates, never duplicates."""
    payload = {"document_id": "doc-idem-1", "pages": 2, "simulate": {"seconds_per_page": 0}}
    first = process_document(payload, _ctx(1))
    second = process_document(payload, _ctx(2))

    assert first["checksum"] == second["checksum"] == analyze("doc-idem-1", 2).checksum
    assert (first["processing_count"], second["processing_count"]) == (1, 2)
    with engine.connect() as conn:
        rows = conn.execute(text("SELECT processing_count FROM processed_documents "
                                 "WHERE document_id = 'doc-idem-1'")).all()
    assert rows == [(2,)]


def test_simulation_with_chaos_keeps_every_invariant(engine: Engine, tmp_path: Path) -> None:
    """A small version of the 500-document demo, with workers being hard-killed."""
    cfg = SimConfig(
        documents=40, workers=3, concurrency=3, duplicates=10, conflicts=3,
        corrupt_rate=0.1, transient_rate=0.15, crash_rate=0.04, crash_after_write_rate=0.08,
        slow_rate=0.03, timeout_seconds=3, lease_seconds=3, chaos_interval=4.0,
        deadline_seconds=240, seed=11, log_dir=tmp_path,
    )
    lines: list[str] = []
    with TestClient(create_app()) as client:
        report = run_simulation(cfg, client=client, log=lines.append)

    summary = format_report(report)
    assert report.ok, summary + "\n" + "\n".join(lines)
    assert report.submitted == 40 and report.jobs_in_db == 40
    assert report.duplicate_replays == 10 and report.conflicts_rejected == 3
    assert sum(report.by_status.values()) == 40
    assert report.workers_killed >= 1
    assert report.documents_stored >= report.by_status.get("COMPLETED", 0)
