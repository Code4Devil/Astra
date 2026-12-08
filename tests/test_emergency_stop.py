"""
Unit tests for Astra 2.0 Emergency Stop (Kill Switch) System.
"""

import asyncio
from pathlib import Path
import subprocess
import tempfile
import unittest

from astra.config.settings import AstraSettings
from astra.events.bus import AsyncEventBus
from astra.events.events import EmergencyStopTriggered, SecurityChallengeIssued
from astra.security.emergency_stop import EmergencyStopManager
from astra.security.gateway import SecurityGateway


class TestEmergencyStop(unittest.IsolatedAsyncioTestCase):

    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.workspace = Path(self.tmp.name) / "workspace"
        self.workspace.mkdir(parents=True, exist_ok=True)

        self.settings = AstraSettings()
        self.settings.security.workspace_root = str(self.workspace)
        self.settings.security.allowed_directories = [str(self.workspace)]

        self.bus = AsyncEventBus(max_queue_size=50)
        await self.bus.start()

        self.gateway = SecurityGateway(event_bus=self.bus, settings=self.settings)
        self.stop_manager = EmergencyStopManager(event_bus=self.bus, gateway=self.gateway)

    async def asyncTearDown(self):
        await self.bus.stop(timeout=1.0)
        self.tmp.cleanup()

    async def test_emergency_stop_kills_subprocesses_and_revokes_challenges(self):
        # 1. Spawn a dummy background subprocess and register it
        proc = subprocess.Popen(["sleep", "60"], start_new_session=True)
        self.stop_manager.register_process(proc)
        self.assertIsNone(proc.poll())  # Running

        # 2. Suspend a Tier 2 challenge
        received_critical_events = []
        self.bus.subscribe(EmergencyStopTriggered, lambda ev: received_critical_events.append(ev))

        target_file = self.workspace / "test.txt"
        auth_task = asyncio.create_task(
            self.gateway.evaluate_and_authorize(
                tool_name="filesystem_delete",
                arguments={"path": str(target_file), "backup_first": False},
            )
        )

        # Allow challenge to register
        await asyncio.sleep(0.05)
        self.assertEqual(len(self.gateway.list_pending_challenges()), 1)

        # 3. TRIGGER EMERGENCY STOP
        result = await self.stop_manager.trigger(
            trigger_source="hardware_shortcut",
            reason="User pressed Emergency Kill Switch",
        )

        self.assertEqual(result["status"], "emergency_stop_executed")
        self.assertGreaterEqual(result["processes_killed"], 1)
        self.assertEqual(result["challenges_revoked"], 1)

        # 4. Verify subprocess was terminated
        self.assertIsNotNone(proc.poll())

        # 5. Verify challenge future was resolved with rejection
        approved, reason = await auth_task
        self.assertFalse(approved)

        # 6. Verify critical event was received on the bus
        await self.bus.wait_idle()
        self.assertEqual(len(received_critical_events), 1)
        self.assertEqual(received_critical_events[0].trigger_source, "hardware_shortcut")
