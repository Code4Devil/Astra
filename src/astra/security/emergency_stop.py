"""
Emergency Stop Kill Switch Manager for Astra 2.0.

Provides immediate system override: halts active LLM reasoning loops,
kills child process subtrees, revokes pending security challenges, and emits
high-priority EmergencyStopTriggered events.
"""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import subprocess
from typing import Optional, Set

from astra.events.bus import AsyncEventBus
from astra.events.events import EmergencyStopTriggered
from astra.security.gateway import SecurityGateway

logger = logging.getLogger("astra.security.emergency_stop")


class EmergencyStopManager:
    """
    Global Emergency Kill Switch orchestrator.
    """

    def __init__(
        self,
        event_bus: AsyncEventBus,
        gateway: SecurityGateway,
    ):
        self.event_bus = event_bus
        self.gateway = gateway
        self._tracked_processes: Set[subprocess.Popen] = set()
        self._active_future_cancels: Set[asyncio.Task] = set()

    def register_process(self, process: subprocess.Popen) -> None:
        """Tracks an active child process (e.g. terminal execution)."""
        self._tracked_processes.add(process)

    def unregister_process(self, process: subprocess.Popen) -> None:
        """Removes a finished child process from tracking."""
        self._tracked_processes.discard(process)

    async def trigger(
        self,
        trigger_source: str = "manual",
        reason: str = "Emergency stop activated by user",
    ) -> dict:
        """
        Executes immediate global emergency shutdown:
        1. Emits EmergencyStopTriggered event on CRITICAL priority
        2. Revokes all pending security challenges
        3. Recursively kills all tracked subprocesses with SIGTERM then SIGKILL
        """
        logger.critical(
            "EMERGENCY STOP TRIGGERED! Source: '%s', Reason: '%s'",
            trigger_source,
            reason,
        )

        # 1. Publish critical event
        stop_event = EmergencyStopTriggered(
            trigger_source=trigger_source,
            reason=reason,
        )
        await self.event_bus.publish(stop_event)

        # 2. Revoke all pending security challenges
        revoked_challenges = self.gateway.revoke_all_challenges(reason=reason)

        # 3. Kill tracked child processes
        killed_processes = 0
        for proc in list(self._tracked_processes):
            try:
                if proc.poll() is None:
                    # Kill process group if running in new session
                    try:
                        os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                    except (ProcessLookupError, PermissionError):
                        proc.kill()
                    try:
                        proc.wait(timeout=1.0)
                    except Exception:
                        pass
                    killed_processes += 1
            except Exception as e:
                logger.error("Error terminating tracked process %s: %s", proc.pid, e)
        self._tracked_processes.clear()

        # 4. Cancel tracked async reasoning tasks
        cancelled_tasks = 0
        for task in list(self._active_future_cancels):
            if not task.done():
                task.cancel()
                cancelled_tasks += 1
        self._active_future_cancels.clear()

        logger.info(
            "Emergency Stop completed: %d challenges revoked, %d processes killed, %d tasks cancelled.",
            revoked_challenges,
            killed_processes,
            cancelled_tasks,
        )

        return {
            "status": "emergency_stop_executed",
            "challenges_revoked": revoked_challenges,
            "processes_killed": killed_processes,
            "tasks_cancelled": cancelled_tasks,
            "reason": reason,
        }
