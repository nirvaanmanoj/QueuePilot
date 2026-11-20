from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
import redis

from app.errors import BadRequestError
from app.queue.signals import MAX_PENDING_TOKENS, notify_jobs_available, wakeup_key
from app.services.queries import decode_cursor, encode_cursor

# --- cursor ---------------------------------------------------------------------


def test_cursor_round_trip() -> None:
    ts = datetime(2026, 11, 19, 12, 30, 45, 123456, tzinfo=UTC)
    job_id = uuid.uuid4()
    assert decode_cursor(encode_cursor(ts, job_id)) == (ts, job_id)


@pytest.mark.parametrize("bad", ["", "not-base64!!", "aGVsbG8", "MjAyNnxub3QtYS11dWlk"])
def test_garbage_cursor_is_a_client_error(bad: str) -> None:
    with pytest.raises(BadRequestError, match="invalid cursor"):
        decode_cursor(bad)


# --- doorbell -------------------------------------------------------------------


class _FakePipeline:
    def __init__(self, store: dict[str, list[str]]) -> None:
        self.store = store
        self.ops: list[tuple[str, Any]] = []

    def lpush(self, key: str, *values: str) -> None:
        self.ops.append(("lpush", (key, values)))

    def ltrim(self, key: str, start: int, end: int) -> None:
        self.ops.append(("ltrim", (key, start, end)))

    def execute(self) -> None:
        for op, args in self.ops:
            if op == "lpush":
                key, values = args
                self.store.setdefault(key, [])[:0] = list(values)
            else:
                key, start, end = args
                self.store[key] = self.store.get(key, [])[start : end + 1]


class _FakeRedis:
    def __init__(self) -> None:
        self.store: dict[str, list[str]] = {}

    def pipeline(self, transaction: bool = True) -> _FakePipeline:
        return _FakePipeline(self.store)


class _BrokenRedis:
    def pipeline(self, transaction: bool = True) -> Any:
        raise redis.ConnectionError("connection refused")


def test_notify_pushes_one_token_per_job() -> None:
    fake = _FakeRedis()
    assert notify_jobs_available(fake, count=3) is True  # type: ignore[arg-type]
    assert len(fake.store[wakeup_key()]) == 3


def test_notify_list_is_bounded() -> None:
    fake = _FakeRedis()
    for _ in range(3):
        notify_jobs_available(fake, count=MAX_PENDING_TOKENS)  # type: ignore[arg-type]
    assert len(fake.store[wakeup_key()]) == MAX_PENDING_TOKENS


def test_notify_never_raises_when_redis_is_down() -> None:
    assert notify_jobs_available(_BrokenRedis(), count=1) is False  # type: ignore[arg-type]


def test_notify_zero_is_a_no_op() -> None:
    fake = _FakeRedis()
    assert notify_jobs_available(fake, count=0) is True  # type: ignore[arg-type]
    assert fake.store == {}


def test_wakeup_key_is_namespaced_per_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.config import get_settings

    monkeypatch.setenv("REDIS_KEY_PREFIX", "staging")
    get_settings.cache_clear()
    assert wakeup_key() == "staging:wakeup"
