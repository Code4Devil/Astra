"""
Unit tests for Astra 2.0 Core Lifecycle and Session Token Management.
"""

import asyncio
from pathlib import Path
import tempfile
import unittest

from astra.config.settings import AstraSettings
from astra.core.lifecycle import DaemonLifecycleManager, LifecycleState
from astra.core.security_token import (
    generate_session_token,
    read_session_token,
    remove_session_token,
    verify_session_token,
)
from astra.events.bus import AsyncEventBus


class TestCore(unittest.IsolatedAsyncioTestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.token_path = Path(self.tmp.name) / "session.token"

    def tearDown(self):
        self.tmp.cleanup()

    def test_session_token_flow(self):
        # 1. Generate token
        token = generate_session_token(self.token_path)
        self.assertTrue(self.token_path.exists())
        self.assertGreater(len(token), 20)

        # 2. Permissions check: should be 0600
        mode = oct(self.token_path.stat().st_mode & 0o777)
        self.assertEqual(mode, "0o600")

        # 3. Read token
        read_val = read_session_token(self.token_path)
        self.assertEqual(token, read_val)

        # 4. Verify token
        self.assertTrue(verify_session_token(token, self.token_path))
        self.assertFalse(verify_session_token("invalid_token", self.token_path))
        self.assertFalse(verify_session_token("", self.token_path))

        # 5. Remove token
        remove_session_token(self.token_path)
        self.assertFalse(self.token_path.exists())
        self.assertIsNone(read_session_token(self.token_path))
        self.assertFalse(verify_session_token(token, self.token_path))

    async def test_daemon_lifecycle(self):
        settings = AstraSettings()
        bus = AsyncEventBus(max_queue_size=50)
        manager = DaemonLifecycleManager(event_bus=bus, settings=settings, token_path=self.token_path)

        startup_log = []
        shutdown_log = []

        manager.on_startup(lambda: startup_log.append("step1"))
        manager.on_startup(lambda: startup_log.append("step2"))

        manager.on_shutdown(lambda: shutdown_log.append("down1"))
        manager.on_shutdown(lambda: shutdown_log.append("down2"))

        self.assertEqual(manager.state, LifecycleState.INITIALIZING)

        await manager.startup()
        self.assertEqual(manager.state, LifecycleState.RUNNING)
        self.assertTrue(manager.is_running)
        self.assertTrue(bus.is_running)
        self.assertTrue(self.token_path.exists())
        self.assertEqual(startup_log, ["step1", "step2"])

        # Check diagnostics
        diag = manager.get_system_diagnostics()
        self.assertEqual(diag["status"], "healthy")
        self.assertTrue(diag["event_bus_running"])

        await manager.shutdown()
        self.assertEqual(manager.state, LifecycleState.STOPPED)
        self.assertFalse(manager.is_running)
        self.assertFalse(bus.is_running)
        self.assertFalse(self.token_path.exists())
        # Shutdown hooks execute in REVERSE order
        self.assertEqual(shutdown_log, ["down2", "down1"])
