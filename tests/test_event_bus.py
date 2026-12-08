"""
Unit tests for Astra 2.0 AsyncEventBus and Core Event Schemas.
"""

import asyncio
from datetime import datetime, timezone
import unittest

from astra.events.events import (
    BaseEvent,
    EmergencyStopTriggered,
    EventPriority,
    ReminderTriggered,
    SecurityChallengeIssued,
    TaskCompleted,
    TaskCreated,
    VoiceInputReceived,
    WindowChanged,
)
from astra.events.bus import AsyncEventBus


class TestAsyncEventBus(unittest.IsolatedAsyncioTestCase):

    async def asyncSetUp(self):
        self.bus = AsyncEventBus(max_queue_size=100)
        await self.bus.start()

    async def asyncTearDown(self):
        await self.bus.stop(timeout=1.0)

    async def test_typed_subscription_and_dispatch(self):
        received_windows = []
        received_all = []

        self.bus.subscribe(WindowChanged, lambda ev: received_windows.append(ev))
        self.bus.subscribe(BaseEvent, lambda ev: received_all.append(ev))

        event1 = WindowChanged(window_class="kitty", title="terminal", workspace_id=1)
        event2 = VoiceInputReceived(transcript="hello world", duration_ms=1200)

        await self.bus.publish(event1)
        await self.bus.publish(event2)
        await self.bus.wait_idle()

        self.assertEqual(len(received_windows), 1)
        self.assertEqual(received_windows[0].window_class, "kitty")
        self.assertEqual(len(received_all), 2)

    async def test_priority_ordering(self):
        """Verify CRITICAL priority pops before NORMAL/LOW when queued."""
        processed_order = []

        # Stop worker temporarily so we can queue multiple items with different priorities
        await self.bus.stop()

        bus2 = AsyncEventBus(max_queue_size=100)
        bus2.subscribe(BaseEvent, lambda ev: processed_order.append(ev.event_id))

        low_ev = BaseEvent(event_id="low_1", priority=EventPriority.LOW)
        normal_ev = BaseEvent(event_id="norm_1", priority=EventPriority.NORMAL)
        critical_ev = EmergencyStopTriggered(event_id="crit_1")  # priority=CRITICAL

        # Queue low and normal first, then critical
        await bus2.publish(low_ev)
        await bus2.publish(normal_ev)
        await bus2.publish(critical_ev)

        # Now start bus2
        await bus2.start()
        await bus2.wait_idle()
        await bus2.stop()

        # Critical must be processed first!
        self.assertEqual(processed_order[0], "crit_1")
        # Then normal, then low
        self.assertEqual(processed_order[1], "norm_1")
        self.assertEqual(processed_order[2], "low_1")

    async def test_dead_letter_error_containment(self):
        """Verify an uncaught handler error goes to dead letter without crashing the bus."""
        dead_letters = []
        successful_runs = []

        def failing_handler(ev: BaseEvent):
            raise RuntimeError("Intentional handler explosion")

        def good_handler(ev: BaseEvent):
            successful_runs.append(ev.event_id)

        self.bus.subscribe(TaskCreated, failing_handler)
        self.bus.subscribe(TaskCreated, good_handler)
        self.bus.subscribe_dead_letter(lambda ev, exc: dead_letters.append((ev, exc)))

        event = TaskCreated(task_id="task-123", tool_name="terminal_execute")
        await self.bus.publish(event)
        await self.bus.wait_idle()

        # Good handler must still have executed successfully!
        self.assertEqual(successful_runs, [event.event_id])

        # Dead letter should have caught the failure
        self.assertEqual(len(dead_letters), 1)
        ev, exc = dead_letters[0]
        self.assertEqual(ev.event_id, event.event_id)
        self.assertIn("Intentional handler explosion", str(exc))

        # Bus should still be running and healthy
        self.assertTrue(self.bus.is_running)

    async def test_unsubscribe(self):
        received = []
        unsub = self.bus.subscribe(ReminderTriggered, lambda ev: received.append(ev))

        await self.bus.publish(ReminderTriggered(reminder_id="rem-1", title="Stretch"))
        await self.bus.wait_idle()
        self.assertEqual(len(received), 1)

        unsub()
        await self.bus.publish(ReminderTriggered(reminder_id="rem-2", title="Drink water"))
        await self.bus.wait_idle()
        self.assertEqual(len(received), 1)  # No second event received

    async def test_event_serialization(self):
        event = SecurityChallengeIssued(
            challenge_id="ch-99",
            tool_name="git_push",
            parameters={"remote": "origin", "branch": "main"},
            risk_reason="Modifying remote git repository",
            nonce="nonce-123",
            expires_at=datetime.now(timezone.utc),
        )
        data = event.to_dict()
        self.assertEqual(data["event_type"], "security_challenge_issued")
        self.assertEqual(data["challenge_id"], "ch-99")
        self.assertEqual(data["tool_name"], "git_push")
        self.assertEqual(data["priority"], "HIGH")
