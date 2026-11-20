"""FastAPI application factory.

Run locally (from the backend/ folder, with the virtual env active):
    uvicorn app.api.main:app --reload
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Response
from fastapi.middleware.cors import CORSMiddleware
from prometheus_client import CONTENT_TYPE_LATEST, REGISTRY, generate_latest

from app import __version__
from app.api.errors import install_error_handlers
from app.api.middleware import ObservabilityMiddleware
from app.api.routes import dead_letter, health, jobs, stats, workers
from app.config import Settings, get_settings
from app.logging_setup import configure_logging
from app.metrics import register_state_collector

log = logging.getLogger("queuepilot.api")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level, settings.log_format)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        log.info("api starting", extra={"env": settings.app_env, "version": __version__})
        yield
        log.info("api stopping")

    app = FastAPI(title="QueuePilot", version=__version__, lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["Idempotent-Replayed", "Location", "X-Request-ID"],  # readable by browser JS
    )
    app.add_middleware(ObservabilityMiddleware)
    install_error_handlers(app)
    app.include_router(health.router)
    app.include_router(jobs.router)
    app.include_router(stats.router)
    app.include_router(dead_letter.router)
    app.include_router(workers.router)
    register_state_collector()

    @app.get("/", tags=["meta"])
    def root() -> dict[str, str]:
        return {"service": "queuepilot", "version": __version__}

    @app.get("/metrics", tags=["monitoring"], include_in_schema=False)
    def prometheus_metrics() -> Response:
        return Response(generate_latest(REGISTRY), media_type=CONTENT_TYPE_LATEST)

    return app


# Module-level instance for `uvicorn app.api.main:app`. Settings are loaded
# lazily here, so importing this module without config fails loudly and early.
app = create_app()
