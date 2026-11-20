"""The Redis "doorbell".

After a job becomes QUEUED and the transaction has COMMITTED, we push a token
onto a Redis list. Idle workers block on that list (BLPOP) and wake up
immediately instead of waiting for their next poll.

The token carries no authority: it does not say *which* job to run, and a
worker that wakes up still claims work from PostgreSQL. So if Redis loses
tokens, duplicates them, or is down entirely, nothing is lost or run twice;
workers just fall back to polling every POLL_INTERVAL_SECONDS.

Keys are namespaced by REDIS_KEY_PREFIX so several environments can share one
Redis server. (Separate Redis database numbers are NOT enough on Garnet: a
blocked BLPOP on "queuepilot:wakeup" in db 0 stops a waiter on the same key
name in db 15 from being woken. Distinct key names avoid that entirely.)
"""

from __future__ import annotations

import logging

import redis

from app.config import get_settings

# Bound the list so a long Redis-only backlog (no workers running) can't grow forever.
MAX_PENDING_TOKENS = 1000

log = logging.getLogger("queuepilot.signals")


def wakeup_key() -> str:
    return f"{get_settings().redis_key_prefix}:wakeup"


def notify_jobs_available(client: redis.Redis, count: int = 1) -> bool:
    """Ring the doorbell `count` times. Never raises: returns False on failure."""
    if count <= 0:
        return True
    key = wakeup_key()
    try:
        pipe = client.pipeline(transaction=False)
        pipe.lpush(key, *(["1"] * min(count, MAX_PENDING_TOKENS)))
        pipe.ltrim(key, 0, MAX_PENDING_TOKENS - 1)
        pipe.execute()
        return True
    except redis.RedisError as exc:
        log.warning("wake-up signal failed; workers will poll instead", extra={"error": repr(exc)})
        return False
