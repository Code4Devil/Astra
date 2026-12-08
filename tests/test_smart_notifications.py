"""
Unit Tests for Smart Notification Engine & Actuator in Astra 2.0 (Phase 5).
"""

import asyncio
from datetime import datetime, time as dtime
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from astra.actuators.notifications import NotificationActuator
from astra.brain.reasoning import ReasoningEngine
from astra.desktop.notifications import (
    NotificationItem,
    NotificationPriority,
    NotificationTarget,
    SmartNotificationManager,
)
from astra.desktop.system_control import SystemControl


class TestSmartNotificationManager(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.history_file = Path(self.tmp.name) / "test_notifications.json"
        self.mock_system = MagicMock(spec=SystemControl)
        self.mock_system.send_notification = AsyncMock(return_value={"status": "success", "title": "Test"})

        self.mock_phone = MagicMock()
        self.mock_phone.client = MagicMock()
        self.mock_phone.client.ping_phone = AsyncMock(return_value={"status": "success", "message": "Ping sent"})

        self.manager = SmartNotificationManager(
            system_control=self.mock_system,
            phone_service=self.mock_phone,
            history_path=self.history_file,
            dedup_window_seconds=10.0,
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_priority_inference(self):
        # Critical
        self.assertEqual(
            self.manager.infer_priority("Security alert", "Unauthorized access detected"),
            NotificationPriority.CRITICAL,
        )
        self.assertEqual(
            self.manager.infer_priority("System warning", "Emergency shutdown requested", category="security"),
            NotificationPriority.CRITICAL,
        )

        # High
        self.assertEqual(
            self.manager.infer_priority("Phone Call", "Incoming call from John"),
            NotificationPriority.HIGH,
        )
        self.assertEqual(
            self.manager.infer_priority("Meeting in 5 min", "Sprint planning", category="calendar"),
            NotificationPriority.HIGH,
        )

        # Low
        self.assertEqual(
            self.manager.infer_priority("Sync complete", "Telemetry cached", category="telemetry"),
            NotificationPriority.LOW,
        )

        # Normal
        self.assertEqual(
            self.manager.infer_priority("General Notice", "Workspace ready"),
            NotificationPriority.NORMAL,
        )

    async def test_duplicate_suppression(self):
        res1 = await self.manager.send_notification(
            title="Build Finished",
            body="All unit tests passed",
            priority="normal",
        )
        self.assertEqual(res1["status"], "success")
        self.assertEqual(len(self.manager._history), 1)
        self.assertEqual(self.manager._history[0].repeat_count, 1)

        # Immediate duplicate
        res2 = await self.manager.send_notification(
            title="Build Finished",
            body="All unit tests passed",
            priority="normal",
        )
        self.assertEqual(res2["status"], "duplicate_suppressed")
        self.assertEqual(res2["repeat_count"], 2)
        # History length remains 1, repeat count incremented
        self.assertEqual(len(self.manager._history), 1)
        self.assertEqual(self.manager._history[0].repeat_count, 2)

        # Different title/body delivers normally
        res3 = await self.manager.send_notification(
            title="New Notification",
            body="Different content",
        )
        self.assertEqual(res3["status"], "success")
        self.assertEqual(len(self.manager._history), 2)

    def test_quiet_hours_window_calculation(self):
        self.manager.set_quiet_hours(enabled=True, start_time="22:00", end_time="07:00")
        self.assertTrue(self.manager.quiet_hours_enabled)

        # 23:30 is in quiet hours (overnight)
        dt_night = datetime(2026, 11, 29, 23, 30, 0)
        self.assertTrue(self.manager.is_in_quiet_hours(dt_night))

        # 04:15 is in quiet hours (early morning)
        dt_early = datetime(2026, 11, 30, 4, 15, 0)
        self.assertTrue(self.manager.is_in_quiet_hours(dt_early))

        # 14:00 is outside quiet hours
        dt_afternoon = datetime(2026, 11, 29, 14, 0, 0)
        self.assertFalse(self.manager.is_in_quiet_hours(dt_afternoon))

    async def test_quiet_hours_delivery_filtering(self):
        self.manager.set_quiet_hours(enabled=True, start_time="00:00", end_time="23:59")
        # Ensure we are inside quiet hours
        with patch.object(self.manager, "is_in_quiet_hours", return_value=True):
            # Normal notification should be silenced
            res_norm = await self.manager.send_notification(
                title="Low Priority Update",
                body="Just letting you know",
                priority="normal",
            )
            self.assertEqual(res_norm["status"], "silenced_by_quiet_hours")
            self.mock_system.send_notification.assert_not_called()

            # Critical notification MUST bypass quiet hours
            res_crit = await self.manager.send_notification(
                title="Critical Security Challenge",
                body="Authorize sudo action",
                priority="critical",
            )
            self.assertEqual(res_crit["status"], "success")
            self.mock_system.send_notification.assert_called_once()

    async def test_multi_target_dispatch(self):
        # Desktop only
        await self.manager.send_notification(
            title="Desktop Note",
            body="On screen only",
            target="desktop",
        )
        self.mock_system.send_notification.assert_called()
        self.mock_phone.client.ping_phone.assert_not_called()

        # Android only
        self.mock_system.send_notification.reset_mock()
        await self.manager.send_notification(
            title="Phone Note",
            body="On mobile only",
            target="android",
        )
        self.mock_system.send_notification.assert_not_called()
        self.mock_phone.client.ping_phone.assert_called()

        # Both targets
        self.mock_system.send_notification.reset_mock()
        self.mock_phone.client.ping_phone.reset_mock()
        res_both = await self.manager.send_notification(
            title="Both Note",
            body="Everywhere",
            target="both",
        )
        self.assertEqual(res_both["status"], "success")
        self.mock_system.send_notification.assert_called()
        self.mock_phone.client.ping_phone.assert_called()

    async def test_history_and_status(self):
        await self.manager.send_notification(title="First", body="1", priority="low")
        await self.manager.send_notification(title="Second", body="2", priority="high")

        # List
        items = self.manager.list_notifications(limit=10)
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["title"], "Second")

        # Filter by priority
        high_items = self.manager.list_notifications(priority="high")
        self.assertEqual(len(high_items), 1)
        self.assertEqual(high_items[0]["title"], "Second")

        # Mark read
        self.assertFalse(items[0]["read"])
        res_read = self.manager.mark_as_read(items[0]["id"])
        self.assertEqual(res_read["status"], "success")

        unread = self.manager.list_notifications(unread_only=True)
        self.assertEqual(len(unread), 1)
        self.assertEqual(unread[0]["title"], "First")

        # Status
        status = self.manager.get_status()
        self.assertEqual(status["total_notifications"], 2)
        self.assertEqual(status["unread_count"], 1)

        # Clear
        res_clr = self.manager.clear_history()
        self.assertEqual(res_clr["cleared_count"], 2)
        self.assertEqual(len(self.manager._history), 0)


class TestNotificationActuator(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.mock_manager = MagicMock(spec=SmartNotificationManager)
        self.mock_manager.send_notification = AsyncMock(return_value={"status": "success", "id": "123"})
        self.mock_manager.list_notifications = MagicMock(return_value=[{"id": "123", "title": "Test"}])
        self.mock_manager.mark_as_read = MagicMock(return_value={"status": "success"})
        self.mock_manager.clear_history = MagicMock(return_value={"status": "success", "cleared_count": 1})
        self.mock_manager.get_status = MagicMock(return_value={"status": "active", "total_notifications": 1})
        self.mock_manager.set_quiet_hours = MagicMock(return_value={"status": "success", "quiet_hours_enabled": True})

        self.actuator = NotificationActuator(manager=self.mock_manager)

    async def test_actuator_actions(self):
        # send
        res_send = await self.actuator.execute("send", {"title": "Ping", "body": "Pong", "priority": "high"})
        self.assertEqual(res_send["status"], "success")
        self.mock_manager.send_notification.assert_called_once()

        # list
        res_list = await self.actuator.execute("list", {"limit": 5})
        self.assertEqual(res_list["status"], "success")
        self.assertEqual(len(res_list["notifications"]), 1)

        # mark_read
        res_read = await self.actuator.execute("mark_read", {"notification_id": "123"})
        self.assertEqual(res_read["status"], "success")

        # clear
        res_clr = await self.actuator.execute("clear", {})
        self.assertEqual(res_clr["status"], "success")

        # status
        res_stat = await self.actuator.execute("status", {})
        self.assertEqual(res_stat["status"], "active")

        # set_quiet_hours
        res_qh = await self.actuator.execute("set_quiet_hours", {"enabled": True, "start_time": "23:00"})
        self.assertEqual(res_qh["status"], "success")


class TestReasoningNotificationSelection(unittest.TestCase):
    def setUp(self):
        self.engine = ReasoningEngine(llm_provider=MagicMock(), security_gateway=MagicMock())

    def test_notification_tool_selection(self):
        test_queries = [
            "send a notification that backup completed",
            "ping my phone with message hello",
            "what notifications did I receive recently?",
            "check unread alerts",
            "turn on quiet hours from 22:00 to 08:00",
            "enable do not disturb",
        ]
        for q in test_queries:
            tools = self.engine.select_tools_for_turn(q)
            self.assertIsNotNone(tools, f"Expected tool selection for: {q}")
            tool_names = [t["function"]["name"] for t in tools]
            self.assertIn("notification_control", tool_names, f"Expected 'notification_control' for '{q}'")


if __name__ == "__main__":
    unittest.main()
