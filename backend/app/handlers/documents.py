"""`document.process`: a realistic, idempotent handler for the demo.

What it does
  1. "Reads" the document: synthesises its text deterministically from the
     document id (same id -> same text, on every attempt).
  2. Analyses it: word count, SHA-256 checksum, title.
  3. Stores the result with an UPSERT keyed on document_id. Running it twice
     leaves ONE row; processing_count records how many times it really ran.

Fault injection (all optional, set per job in payload["simulate"])
  transient_rate          raise a retryable error ("OCR service timeout")
  crash_rate              kill the job process before doing the work
  crash_after_write_rate  kill it AFTER the upsert committed but before the
                          worker could record success: the classic
                          at-least-once case. The retry runs the job again and
                          the upsert absorbs the duplicate (processing_count 2).
  slow_rate               hang far beyond timeout_seconds (gets killed)
  payload["corrupt"]=True -> PermanentError (never retried)

Faults are decided by a RNG seeded with (document_id, attempt, seed), so a
run is reproducible and a document that failed on attempt 1 usually
succeeds on attempt 2, as real transient faults do.
"""

from __future__ import annotations

import hashlib
import os
import random
import time
from collections import Counter
from dataclasses import dataclass
from typing import Any

# Imported at module load (not inside persist()) so a pool process pays this
# cost once when it starts, instead of on its first document.
import psycopg

from app.config import get_settings
from app.handlers.registry import JobContext, PermanentError, handler

VOCABULARY = (
    "invoice contract policy report summary quarterly revenue customer account payment "
    "shipment order warehouse supplier audit compliance renewal schedule budget forecast "
    "claim insurance tenant lease agreement signature approval review department project "
    "milestone delivery risk incident resolution service request ticket priority update"
).split()

MAX_PAGES = 500
WORDS_PER_PAGE = 250


class TransientDocumentError(ConnectionError):
    """A retryable failure of a (simulated) downstream service."""


@dataclass(frozen=True)
class Analysis:
    document_id: str
    pages: int
    word_count: int
    checksum: str
    title: str
    topics: tuple[str, ...]


def analyze(document_id: str, pages: int) -> Analysis:
    """Pure and deterministic: the 'content' of a document depends only on its id."""
    rng = random.Random(f"content:{document_id}")
    words = [rng.choice(VOCABULARY) for _ in range(pages * WORDS_PER_PAGE)]
    text = " ".join(words)
    return Analysis(
        document_id=document_id,
        pages=pages,
        word_count=len(words),
        checksum=hashlib.sha256(text.encode()).hexdigest(),
        title=" ".join(words[:5]).title(),
        topics=tuple(w for w, _ in Counter(words).most_common(3)),
    )


def decide_fault(simulate: dict[str, Any], document_id: str, attempt: int) -> str | None:
    """Which fault (if any) to inject on this attempt. Deterministic."""
    seed = simulate.get("seed", 0)
    roll = random.Random(f"fault:{seed}:{document_id}:{attempt}").random()
    for fault in ("crash", "transient", "slow", "crash_after_write"):
        rate = float(simulate.get(f"{fault}_rate", 0.0))
        if roll < rate:
            return fault
        roll -= rate
    return None


def _validate(payload: dict[str, Any]) -> tuple[str, int]:
    document_id = payload.get("document_id")
    pages = payload.get("pages", 1)
    if not isinstance(document_id, str) or not 1 <= len(document_id) <= 200:
        raise PermanentError("payload.document_id must be a non-empty string (max 200 chars)")
    if not isinstance(pages, int) or isinstance(pages, bool) or not 1 <= pages <= MAX_PAGES:
        raise PermanentError(f"payload.pages must be an integer between 1 and {MAX_PAGES}")
    if payload.get("corrupt"):
        raise PermanentError(f"document {document_id} is corrupt and cannot be parsed")
    return document_id, pages


_UPSERT_SQL = """
    INSERT INTO processed_documents (document_id, job_id, checksum, word_count)
    VALUES (%(document_id)s, %(job_id)s, %(checksum)s, %(word_count)s)
    ON CONFLICT (document_id) DO UPDATE
       SET processing_count  = processed_documents.processing_count + 1,
           job_id            = EXCLUDED.job_id,
           checksum          = EXCLUDED.checksum,
           word_count        = EXCLUDED.word_count,
           last_processed_at = now()
    RETURNING processing_count
"""


def persist(analysis: Analysis, job_id: str) -> int:
    """Idempotent write of the document's result. Returns processing_count."""
    s = get_settings()
    with psycopg.connect(
        host=s.postgres_host, port=s.postgres_port, dbname=s.postgres_db,
        user=s.postgres_user, password=s.postgres_password.get_secret_value(), connect_timeout=5,
    ) as conn:
        row = conn.execute(_UPSERT_SQL, {
            "document_id": analysis.document_id, "job_id": job_id,
            "checksum": analysis.checksum, "word_count": analysis.word_count,
        }).fetchone()
    assert row is not None
    return int(row[0])


@handler("document.process")
def process_document(payload: dict[str, Any], ctx: JobContext) -> dict[str, Any]:
    document_id, pages = _validate(payload)
    simulate: dict[str, Any] = payload.get("simulate") or {}
    fault = decide_fault(simulate, document_id, ctx.attempt)

    if fault == "crash":
        os._exit(137)  # like an OOM kill: no exception, no cleanup
    if fault == "transient":
        raise TransientDocumentError(f"OCR service timed out while reading {document_id}")
    if fault == "slow":
        time.sleep(3600)  # hangs; the worker's timeout kills it

    # Simulated work: ~20 ms per page.
    time.sleep(pages * float(simulate.get("seconds_per_page", 0.02)))
    analysis = analyze(document_id, pages)
    processing_count = persist(analysis, ctx.job_id)

    if fault == "crash_after_write":
        os._exit(137)  # the write is committed, but nobody will hear about it

    about = f" Mostly about: {', '.join(analysis.topics)}." if ctx.expert else ""
    return {
        "summary": f"Read {pages:,} page{'' if pages == 1 else 's'}, {analysis.word_count:,} words.{about}",
        "document_id": document_id,
        "pages": pages,
        "word_count": analysis.word_count,
        "checksum": analysis.checksum,
        "title": analysis.title,
        "processing_count": processing_count,
    }
