"""Live workers, from their Redis heartbeats."""

from __future__ import annotations

from typing import Annotated

import redis
from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.db import get_redis
from app.workers_registry import list_workers

router = APIRouter(tags=["monitoring"])


class WorkerOut(BaseModel):
    worker_id: str
    hostname: str
    pid: int
    concurrency: int
    running: int
    running_job_ids: list[str]
    started_at: str
    last_seen: str
    roles: list[str] = []


class WorkersResponse(BaseModel):
    available: bool  # False if Redis is unreachable (list unknown, not empty)
    workers: list[WorkerOut]


@router.get("/workers", response_model=WorkersResponse, summary="Workers with a live heartbeat")
def workers(rds: Annotated[redis.Redis, Depends(get_redis)]) -> WorkersResponse:
    try:
        found = list_workers(rds)
    except redis.RedisError:
        return WorkersResponse(available=False, workers=[])
    return WorkersResponse(available=True, workers=[WorkerOut.model_validate(w) for w in found])
