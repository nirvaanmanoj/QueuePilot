"""Exponential backoff with jitter.

    delay(attempt) = min(cap, base * 2^(attempt-1)) * random(0.5, 1.0)

With base=2s, cap=300s: ~1-2s, 2-4s, 4-8s, 8-16s, ... never more than 5 min.

* Exponential: a struggling dependency gets more and more breathing room.
* Cap: a job is never parked for absurdly long.
* Jitter: if 500 jobs fail at the same moment (say the database blipped),
  they don't all retry in the same instant and knock it over again
  ("thundering herd"). Keeping the lower half ("equal jitter") guarantees a
  minimum wait, unlike full jitter which can retry immediately.
"""

from __future__ import annotations

import random


def backoff_seconds(
    attempt: int, base: float, cap: float, rng: random.Random | None = None
) -> float:
    """Delay before the retry that follows failed attempt number `attempt` (1-based)."""
    if attempt < 1:
        raise ValueError("attempt is 1-based")
    # min() before multiplying keeps huge attempt numbers from overflowing.
    exponential = base * (2 ** min(attempt - 1, 32))
    ceiling = min(cap, exponential)
    jitter = 0.5 + 0.5 * (rng or random).random()
    return ceiling * jitter
