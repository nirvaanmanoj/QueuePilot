"""The document handler's pure parts: analysis, fault decisions, validation."""

from __future__ import annotations

import pytest

from app.handlers import get_handler
from app.handlers.documents import WORDS_PER_PAGE, _validate, analyze, decide_fault
from app.handlers.registry import PermanentError


def test_registered() -> None:
    assert get_handler("document.process") is not None


def test_analysis_is_deterministic_per_document() -> None:
    a, b = analyze("doc-1", 3), analyze("doc-1", 3)
    assert a == b
    assert a.word_count == 3 * WORDS_PER_PAGE
    assert len(a.checksum) == 64 and a.title


def test_different_documents_have_different_content() -> None:
    assert analyze("doc-1", 3).checksum != analyze("doc-2", 3).checksum


def test_no_faults_by_default() -> None:
    assert all(decide_fault({}, f"doc-{i}", 1) is None for i in range(500))


def test_fault_decision_is_reproducible() -> None:
    sim = {"transient_rate": 0.5, "seed": 3}
    assert [decide_fault(sim, f"d{i}", 1) for i in range(50)] == [decide_fault(sim, f"d{i}", 1) for i in range(50)]


def test_fault_rates_are_roughly_respected() -> None:
    sim = {"transient_rate": 0.2, "crash_rate": 0.05, "crash_after_write_rate": 0.1, "seed": 1}
    faults = [decide_fault(sim, f"doc-{i}", 1) for i in range(20_000)]
    share = {f: faults.count(f) / len(faults) for f in ("transient", "crash", "crash_after_write")}
    assert share["transient"] == pytest.approx(0.2, abs=0.015)
    assert share["crash"] == pytest.approx(0.05, abs=0.01)
    assert share["crash_after_write"] == pytest.approx(0.1, abs=0.01)


def test_a_transient_fault_usually_clears_on_the_next_attempt() -> None:
    sim = {"transient_rate": 0.2, "seed": 1}
    failed_first = [f"doc-{i}" for i in range(2000) if decide_fault(sim, f"doc-{i}", 1) == "transient"]
    failed_again = [d for d in failed_first if decide_fault(sim, d, 2) == "transient"]
    assert len(failed_again) / len(failed_first) == pytest.approx(0.2, abs=0.05)  # independent per attempt


@pytest.mark.parametrize("payload", [
    {},
    {"document_id": ""},
    {"document_id": "d", "pages": 0},
    {"document_id": "d", "pages": "3"},
    {"document_id": "d", "pages": True},
    {"document_id": "d", "pages": 2, "corrupt": True},
])
def test_invalid_or_corrupt_documents_are_permanent_errors(payload: dict) -> None:
    with pytest.raises(PermanentError):
        _validate(payload)
