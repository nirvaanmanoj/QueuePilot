"""Handler registry: maps a job_type string to the Python function that runs it.

    @handler("document.process")
    def process(payload: dict, ctx: JobContext) -> dict:
        ...

Handlers run in a separate child process, so they must be plain module-level
functions, take JSON-compatible input and return a JSON-compatible dict.

Delivery is AT-LEAST-ONCE: after a crash the same job may run again. Handlers
must therefore be idempotent (safe to repeat), e.g. by upserting on a
natural key instead of blindly inserting.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True)
class JobContext:
    """Information a handler may use (e.g. as an idempotency key downstream)."""

    job_id: str
    job_type: str
    attempt: int
    max_attempts: int
    lease_token: int
    worker_id: str
    # True when the worker has the role this task calls for: do the thorough version.
    expert: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class PermanentError(Exception):
    """Raise when retrying cannot help (e.g. malformed payload).

    Phase 5 uses this to send the job straight to FAILED instead of retrying.
    """


Handler = Callable[[dict[str, Any], JobContext], dict[str, Any] | None]

_REGISTRY: dict[str, Handler] = {}


def handler(job_type: str) -> Callable[[Handler], Handler]:
    """Decorator registering `fn` as the handler for `job_type`."""

    def register(fn: Handler) -> Handler:
        existing = _REGISTRY.get(job_type)
        if existing is not None and existing is not fn:
            raise ValueError(f"a handler for {job_type!r} is already registered")
        _REGISTRY[job_type] = fn
        return fn

    return register


def get_handler(job_type: str) -> Handler | None:
    return _REGISTRY.get(job_type)


def registered_job_types() -> list[str]:
    return sorted(_REGISTRY)
