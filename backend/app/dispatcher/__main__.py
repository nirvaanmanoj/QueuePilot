"""Command line entry point:  python -m app.dispatcher [--metrics-port 9100]

Stop with Ctrl+C (or Ctrl+Break / SIGTERM). Safe to run more than one.
"""

from __future__ import annotations

import argparse
import logging
import signal
import sys
from types import FrameType

from prometheus_client import start_http_server

from app.config import get_settings
from app.dispatcher.main import Dispatcher
from app.logging_setup import configure_logging

log = logging.getLogger("queuepilot.dispatcher")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.dispatcher", description=__doc__)
    parser.add_argument("--metrics-port", type=int, default=0,
                        help="serve Prometheus metrics on this port (0 = off)")
    args = parser.parse_args(argv)

    settings = get_settings()
    configure_logging(settings.log_level, settings.log_format)
    dispatcher = Dispatcher(settings)
    if args.metrics_port:
        start_http_server(args.metrics_port, addr=settings.metrics_host)
        log.info("metrics endpoint up", extra={"port": args.metrics_port})

    def on_signal(signum: int, _frame: FrameType | None) -> None:
        log.info("shutdown requested", extra={"signal": signal.Signals(signum).name})
        dispatcher.request_stop()

    signal.signal(signal.SIGINT, on_signal)
    signal.signal(signal.SIGTERM, on_signal)
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, on_signal)

    dispatcher.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
