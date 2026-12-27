"""Worker heartbeats in Redis: "who is alive right now?"

Each worker periodically writes `<prefix>:worker:<id>` with a short TTL. If the
worker dies (even kill -9), it stops refreshing and Redis deletes the key by
itself. That makes Redis a good fit: ephemeral, self-cleaning presence data.

This is for VISIBILITY only (dashboard, metrics, alerts). Job safety never
depends on it: whether a job is still owned is decided by its lease in
PostgreSQL. If Redis loses every heartbeat, no job is affected.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from typing import Any

import redis

from app.config import get_settings


@dataclass(frozen=True)
class WorkerInfo:
    worker_id: str
    hostname: str
    pid: int
    concurrency: int
    running: int
    running_job_ids: list[str]
    started_at: str
    last_seen: str
    roles: list[str]


def _key(worker_id: str) -> str:
    return f"{get_settings().redis_key_prefix}:worker:{worker_id}"


def publish_heartbeat(client: redis.Redis, info: WorkerInfo, ttl_seconds: int) -> None:
    client.set(_key(info.worker_id), json.dumps(asdict(info)), ex=max(ttl_seconds, 1))


def remove_heartbeat(client: redis.Redis, worker_id: str) -> None:
    client.delete(_key(worker_id))


def list_workers(client: redis.Redis) -> list[dict[str, Any]]:
    """All workers with a live heartbeat, sorted by id."""
    pattern = f"{get_settings().redis_key_prefix}:worker:*"
    keys = list(client.scan_iter(match=pattern, count=200))
    if not keys:
        return []
    workers = []
    for raw in client.mget(keys):
        if raw:  # may have expired between SCAN and MGET
            workers.append(json.loads(raw))
    return sorted(workers, key=lambda w: w["worker_id"])
