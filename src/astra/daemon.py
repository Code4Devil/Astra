"""
Main Daemon Entrypoint for Astra 2.0.

Runs the asynchronous event bus and FastAPI service boundary under Uvicorn,
supporting systemd user service management, signal interception, and clean shutdown.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import signal
import sys
from typing import Optional

import uvicorn

from astra.api.app import create_app
from astra.config.settings import AstraSettings, get_settings
from astra.core.lifecycle import DaemonLifecycleManager
from astra.events.bus import AsyncEventBus

logger = logging.getLogger("astra.daemon")


def run_daemon(
    host: Optional[str] = None,
    port: Optional[int] = None,
    log_level: Optional[str] = None,
) -> None:
    """Configures and boots the Astra 2.0 daemon server."""
    settings = get_settings()

    bind_host = host or settings.daemon.host
    bind_port = port or settings.daemon.port
    log_lvl = (log_level or settings.daemon.log_level).lower()

    # Configure root logging
    logging.basicConfig(
        level=getattr(logging, log_lvl.upper(), logging.INFO),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    logger.info("Initializing Astra 2.0 Daemon on %s:%d...", bind_host, bind_port)

    event_bus = AsyncEventBus()
    lifecycle = DaemonLifecycleManager(event_bus=event_bus, settings=settings)
    app = create_app(lifecycle=lifecycle, settings=settings)

    # Run via uvicorn
    uvicorn.run(
        app,
        host=bind_host,
        port=bind_port,
        log_level=log_lvl,
        access_log=False,
    )


def main() -> None:
    """CLI parser for starting the background daemon directly."""
    parser = argparse.ArgumentParser(description="Astra 2.0 Background AI Daemon")
    parser.add_argument("--host", default=None, help="Host to bind to (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=None, help="Port to bind to (default: 8765)")
    parser.add_argument("--log-level", default=None, help="Log level (DEBUG, INFO, WARNING, ERROR)")

    args = parser.parse_args()
    run_daemon(host=args.host, port=args.port, log_level=args.log_level)


if __name__ == "__main__":
    main()
