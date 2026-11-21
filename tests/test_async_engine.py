"""
Unit tests for AsyncAstraEngine and non-blocking security resolution.
"""

import asyncio
import tempfile
import unittest
from pathlib import Path

from astra.communication.event_bus import AsyncEventBus, EventType
from astra.runtime.async_engine import AsyncAstraEngine


class TestAsyncEngine(unittest.IsolatedAsyncioTestCase):
    async def test_async_engine_execution(self):
        bus = AsyncEventBus()
        events_emitted = []

        bus.subscribe("*", lambda ev: events_emitted.append(ev.event_type))

        engine = AsyncAstraEngine(event_bus=bus, confirmation_callback=lambda req: True)
        result = await engine.execute_request_async("open browser and search for pytest")

        self.assertEqual(result["domain"], "browser")
        self.assertEqual(result["action"], "search")
        self.assertTrue(len(result["task_results"]) >= 2)

        # Check emitted event types
        self.assertIn(EventType.INPUT_RECEIVED, events_emitted)
        self.assertIn(EventType.INTENT_PARSED, events_emitted)
        self.assertIn(EventType.PLAN_CREATED, events_emitted)
        self.assertIn(EventType.TASK_STARTED, events_emitted)
        self.assertIn(EventType.TASK_COMPLETED, events_emitted)

    async def test_async_security_challenge_resolution(self):
        bus = AsyncEventBus()
        engine = AsyncAstraEngine(event_bus=bus)  # No sync callback registered

        # Create target file for deletion test
        target_file = Path("/tmp/test_async.txt")
        target_file.write_text("temporary test file", encoding="utf-8")

        captured_challenge = {}

        def on_challenge(ev):
            captured_challenge["request_id"] = ev.data["request_id"]
            # Simulate user clicking "Approve" in the UI after a short delay
            asyncio.create_task(resolve_later(ev.data["request_id"]))

        async def resolve_later(req_id):
            await asyncio.sleep(0.05)
            engine.resolve_confirmation(req_id, approved=True)

        bus.subscribe(EventType.SECURITY_CHALLENGE, on_challenge)

        # Level 2 action: delete_file
        res = await engine.execute_request_async("delete file /tmp/test_async.txt")
        self.assertEqual(res["domain"], "files")
        self.assertEqual(res["action"], "delete_file")
        # Should have captured the challenge and approved it
        self.assertIn("request_id", captured_challenge)
        self.assertEqual(res["task_results"][0]["status"], "SUCCESS")


if __name__ == "__main__":
    unittest.main()
