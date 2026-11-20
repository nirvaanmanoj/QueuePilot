"""Health endpoints.

`/health/live`  -> "is the process up?"  Never touches dependencies, so a
                   database outage doesn't make Docker restart a healthy API.
`/health/ready` -> "can it do useful work?"  Checks PostgreSQL and Redis and
                   returns 503 if either is down (load balancers stop routing).
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from fastapi import APIRouter, Response, status
from pydantic import BaseModel

from app.db import check_database, check_redis

router = APIRouter(prefix="/health", tags=["health"])
log = logging.getLogger("queuepilot.health")


class HealthResponse(BaseModel):
    status: str
    checks: dict[str, str] = {}


def _run_check(name: str, check: Callable[[], None]) -> str:
    try:
        check()
        return "ok"
    except Exception as exc:  # any failure means "not ready"; details go to logs
        log.warning("readiness check failed", extra={"check": name, "error": repr(exc)})
        return "error"


@router.get("/live", response_model=HealthResponse)
def live() -> HealthResponse:
    return HealthResponse(status="ok")


@router.get(
    "/ready",
    response_model=HealthResponse,
    responses={503: {"model": HealthResponse, "description": "A dependency is down"}},
)
def ready(response: Response) -> HealthResponse:
    checks = {
        "database": _run_check("database", check_database),
        "redis": _run_check("redis", check_redis),
    }
    healthy = all(v == "ok" for v in checks.values())
    if not healthy:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return HealthResponse(status="ok" if healthy else "degraded", checks=checks)
