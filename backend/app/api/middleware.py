"""Per-request observability: request id, access log, Prometheus metrics.

Implemented as pure ASGI middleware (not BaseHTTPMiddleware) so it adds no
extra task/stream overhead and sees the final status code of every response.
"""

from __future__ import annotations

import logging
import re
import time
import uuid

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app import metrics
from app.logging_setup import request_id_var

log = logging.getLogger("queuepilot.access")

REQUEST_ID_HEADER = "x-request-id"
# Accept a caller-supplied id (lets a client or proxy trace a request end to end),
# but only if it's safe to echo back and to put in logs.
_VALID_REQUEST_ID = re.compile(r"^[A-Za-z0-9._:-]{1,100}$")
# Skip access-logging these (they're polled constantly); metrics still count them.
_QUIET_PATHS = {"/metrics", "/health/live", "/health/ready"}


def _route_template(scope: Scope) -> str:
    """'/jobs/{job_id}', not '/jobs/7222b8af-...': keeps metric labels bounded."""
    route = scope.get("route")
    path = getattr(route, "path", None)
    return path if isinstance(path, str) else "unmatched"


class ObservabilityMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        incoming = dict(scope["headers"]).get(REQUEST_ID_HEADER.encode(), b"").decode("latin-1")
        request_id = incoming if _VALID_REQUEST_ID.match(incoming) else uuid.uuid4().hex
        token = request_id_var.set(request_id)
        started = time.perf_counter()
        status_code = 500

        async def send_wrapper(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
                message.setdefault("headers", [])
                message["headers"].append((REQUEST_ID_HEADER.encode(), request_id.encode()))
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            elapsed = time.perf_counter() - started
            method, path = scope["method"], scope["path"]
            route = _route_template(scope)
            metrics.HTTP_REQUESTS.labels(method, route, str(status_code)).inc()
            metrics.HTTP_LATENCY.labels(method, route).observe(elapsed)
            if path not in _QUIET_PATHS:
                log.info(
                    "request",
                    extra={"method": method, "path": path, "route": route,
                           "status": status_code, "duration_ms": round(elapsed * 1000, 1)},
                )
            request_id_var.reset(token)
