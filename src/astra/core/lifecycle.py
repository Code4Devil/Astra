"""
Daemon Lifecycle and Subsystem Orchestrator for Astra 2.0.

Coordinates startup sequences, background heartbeats, session token lifecycle,
event bus dispatching, and deterministic graceful shutdown.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from enum import Enum
import inspect
import logging
import os
import signal
from typing import Any, Awaitable, Callable, List, Optional, Union

import psutil

from astra.config.settings import AstraSettings, get_settings
from astra.core.security_token import generate_session_token, remove_session_token
from astra.database.engine import create_database_engine
from astra.events.bus import AsyncEventBus
from astra.events.events import SystemHeartbeat
from astra.memory.service import MemoryService

logger = logging.getLogger("astra.core.lifecycle")

HookCallable = Union[Callable[[], None], Callable[[], Awaitable[None]]]


class LifecycleState(Enum):
    """Lifecycle states of the Astra daemon."""
    INITIALIZING = "INITIALIZING"
    STARTING = "STARTING"
    RUNNING = "RUNNING"
    STOPPING = "STOPPING"
    STOPPED = "STOPPED"
    FAILED = "FAILED"


class DaemonLifecycleManager:
    """
    Central lifecycle orchestrator managing daemon state transitions,
    event bus execution, background telemetry heartbeats, and graceful teardown.
    """

    def __init__(
        self,
        event_bus: Optional[AsyncEventBus] = None,
        settings: Optional[AstraSettings] = None,
        token_path: Optional[Path] = None,
        memory_service: Optional[MemoryService] = None,
    ):
        self.settings = settings or get_settings()
        self.token_path = token_path or self.settings.get_session_token_path()
        self.event_bus = event_bus or AsyncEventBus()
        if memory_service is None:
            from astra.database.engine import _resolve_safe_db_path
            safe_db_path = _resolve_safe_db_path(self.settings.get_db_path())
            db_engine = create_database_engine(safe_db_path)
            self.memory_service = MemoryService(engine=db_engine, db_path=safe_db_path)
            self._owned_engine = True
        else:
            self.memory_service = memory_service
            self._owned_engine = False
        self.state: LifecycleState = LifecycleState.INITIALIZING
        self._startup_hooks: List[HookCallable] = []
        self._shutdown_hooks: List[HookCallable] = []
        self._start_time: Optional[datetime] = None
        self._heartbeat_task: Optional[asyncio.Task[None]] = None
        self._process = psutil.Process(os.getpid()) if hasattr(psutil, "Process") else None

    @property
    def is_running(self) -> bool:
        return self.state == LifecycleState.RUNNING

    @property
    def uptime_seconds(self) -> float:
        if not self._start_time:
            return 0.0
        return (datetime.now(timezone.utc) - self._start_time).total_seconds()

    def on_startup(self, hook: HookCallable) -> None:
        """Registers a callback executed during daemon startup."""
        self._startup_hooks.append(hook)

    def on_shutdown(self, hook: HookCallable) -> None:
        """Registers a callback executed during graceful shutdown (in reverse order)."""
        self._shutdown_hooks.append(hook)

    async def startup(self) -> None:
        """Executes daemon startup sequence in deterministic order."""
        if self.state in (LifecycleState.STARTING, LifecycleState.RUNNING):
            return

        self.state = LifecycleState.STARTING
        logger.info("Astra 2.0 Daemon starting up...")

        try:
            # 1. Start internal event bus
            await self.event_bus.start()

            # 2. Initialize database and memory layer
            if self.memory_service is not None:
                await self.memory_service.initialize()
                logger.info("Initialized persistent database and MemoryService.")

            # 3. Generate local runtime session token
            generate_session_token(self.token_path)
            logger.info("Generated session token at %s", self.token_path)

            # 3. Execute registered subsystem startup hooks
            for hook in self._startup_hooks:
                hook_name = getattr(hook, "__qualname__", getattr(hook, "__name__", str(hook)))
                logger.debug("Executing startup hook: %s", hook_name)
                if inspect.iscoroutinefunction(hook):
                    await hook()  # type: ignore
                else:
                    hook()  # type: ignore

            self._start_time = datetime.now(timezone.utc)
            self.state = LifecycleState.RUNNING

            # 4. Launch background heartbeat
            loop = asyncio.get_running_loop()
            self._heartbeat_task = loop.create_task(
                self._heartbeat_loop(), name="astra-daemon-heartbeat"
            )

            logger.info("Astra 2.0 Daemon running successfully.")

        except Exception as exc:
            self.state = LifecycleState.FAILED
            logger.critical("Fatal error during Astra daemon startup: %s", exc, exc_info=True)
            await self.shutdown()
            raise

    async def shutdown(self) -> None:
        """Executes graceful shutdown sequence in reverse order."""
        if self.state in (LifecycleState.STOPPING, LifecycleState.STOPPED):
            return

        self.state = LifecycleState.STOPPING
        logger.info("Astra 2.0 Daemon shutting down gracefully...")

        # 1. Cancel heartbeat task
        if self._heartbeat_task and not self._heartbeat_task.done():
            self._heartbeat_task.cancel()
            try:
                await self._heartbeat_task
            except asyncio.CancelledError:
                pass

        # 2. Execute registered shutdown hooks in reverse order
        for hook in reversed(self._shutdown_hooks):
            hook_name = getattr(hook, "__qualname__", getattr(hook, "__name__", str(hook)))
            try:
                logger.debug("Executing shutdown hook: %s", hook_name)
                if inspect.iscoroutinefunction(hook):
                    await hook()  # type: ignore
                else:
                    hook()  # type: ignore
            except Exception as hook_err:
                logger.error("Error executing shutdown hook '%s': %s", hook_name, hook_err)

        # 3. Stop event bus (drains queued events)
        await self.event_bus.stop(timeout=2.0)

        # 4. Dispose database engine if owned
        if self._owned_engine and self.memory_service and self.memory_service.engine:
            try:
                await self.memory_service.engine.dispose()
                logger.info("Disposed database engine.")
            except Exception as e:
                logger.warning("Error disposing database engine: %s", e)

        # 5. Remove session token
        remove_session_token(self.token_path)

        self.state = LifecycleState.STOPPED
        logger.info("Astra 2.0 Daemon stopped.")

    def get_system_diagnostics(self) -> dict[str, Any]:
        """Returns current process telemetry (RSS memory, CPU, uptime)."""
        rss_mb = 0.0
        cpu_pct = 0.0
        if self._process:
            try:
                mem_info = self._process.memory_info()
                rss_mb = round(mem_info.rss / (1024 * 1024), 2)
                cpu_pct = round(self._process.cpu_percent(interval=None), 2)
            except Exception:
                pass

        return {
            "status": "healthy" if self.is_running else self.state.value.lower(),
            "uptime_seconds": round(self.uptime_seconds, 2),
            "memory_rss_mb": rss_mb,
            "cpu_percent": cpu_pct,
            "event_bus_running": self.event_bus.is_running,
            "pending_events": self.event_bus.pending_events_count,
        }

    async def _heartbeat_loop(self) -> None:
        """Emits SystemHeartbeat event periodically onto the bus."""
        while self.state == LifecycleState.RUNNING:
            try:
                await asyncio.sleep(60.0)
                diag = self.get_system_diagnostics()
                heartbeat = SystemHeartbeat(
                    uptime_seconds=diag["uptime_seconds"],
                    memory_rss_mb=diag["memory_rss_mb"],
                    cpu_percent=diag["cpu_percent"],
                )
                await self.event_bus.publish(heartbeat)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.warning("Heartbeat loop encountered error: %s", exc)
