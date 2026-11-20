from __future__ import annotations

import random
from collections import Counter

import pytest

from app.queue.backoff import backoff_seconds


@pytest.mark.parametrize(("attempt", "ceiling"), [(1, 2), (2, 4), (3, 8), (4, 16), (5, 32)])
def test_grows_exponentially_within_jitter_band(attempt: int, ceiling: float) -> None:
    rng = random.Random(42)
    for _ in range(200):
        d = backoff_seconds(attempt, base=2, cap=300, rng=rng)
        assert ceiling * 0.5 <= d <= ceiling


def test_is_capped() -> None:
    for attempt in (10, 20, 50):
        assert backoff_seconds(attempt, base=2, cap=300) <= 300


def test_huge_attempt_numbers_do_not_overflow() -> None:
    assert backoff_seconds(10_000, base=2, cap=60) <= 60


def test_jitter_spreads_retries_out() -> None:
    """500 jobs failing together must not all retry at the same instant."""
    rng = random.Random(7)
    delays = [backoff_seconds(3, base=2, cap=300, rng=rng) for _ in range(500)]
    # Spread across the whole 4-8 s window ...
    assert min(delays) < 4.2 and max(delays) > 7.8
    # ... and no 100 ms slot gets more than ~3x its fair share (500 / 40 = 12.5).
    slots = Counter(int(d * 10) for d in delays)
    assert max(slots.values()) <= 40


def test_attempt_is_one_based() -> None:
    with pytest.raises(ValueError):
        backoff_seconds(0, base=1, cap=1)
