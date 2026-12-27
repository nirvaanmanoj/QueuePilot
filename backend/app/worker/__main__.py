"""Command line entry point:  python -m app.worker [--concurrency N]

Stop with Ctrl+C (or Ctrl+Break / SIGTERM): the worker finishes running jobs
first. Run this command several times to get several independent workers.
"""

from __future__ import annotations

import argparse
import logging
import signal
import sys
from types import FrameType

from prometheus_client import start_http_server

from app.config import get_settings
from app.logging_setup import configure_logging
from app.roles import ROLE_LABELS
from app.worker.main import Worker

log = logging.getLogger("queuepilot.worker")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.worker", description=__doc__)
    parser.add_argument("--concurrency", type=int, default=None,
                        help="jobs this worker runs at once (default: WORKER_CONCURRENCY)")
    parser.add_argument("--worker-id", default=None, help="override the generated worker id")
    parser.add_argument("--roles", default=None,
                        help=f"comma-separated roles it takes tasks for: {', '.join(ROLE_LABELS)} (default: all)")
    parser.add_argument("--metrics-port", type=int, default=0,
                        help="serve Prometheus metrics on this port (0 = off)")
    args = parser.parse_args(argv)
    roles = [r.strip() for r in args.roles.split(",") if r.strip()] if args.roles else None
    if unknown := set(roles or []) - set(ROLE_LABELS):
        parser.error(f"unknown roles: {', '.join(sorted(unknown))}")

    settings = get_settings()
    configure_logging(settings.log_level, settings.log_format)
    worker = Worker(settings, concurrency=args.concurrency, worker_id=args.worker_id, roles=roles)
    if args.metrics_port:
        start_http_server(args.metrics_port, addr=settings.metrics_host)
        log.info("metrics endpoint up", extra={"port": args.metrics_port, "worker_id": worker.worker_id})

    def on_signal(signum: int, _frame: FrameType | None) -> None:
        log.info("shutdown requested", extra={"signal": signal.Signals(signum).name,
                                              "worker_id": worker.worker_id})
        worker.request_stop()

    signal.signal(signal.SIGINT, on_signal)
    signal.signal(signal.SIGTERM, on_signal)
    if hasattr(signal, "SIGBREAK"):  # Windows: Ctrl+Break / CTRL_BREAK_EVENT
        signal.signal(signal.SIGBREAK, on_signal)

    worker.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
