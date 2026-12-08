"""
Unit Tests for Daily Briefing Service, Actuator & Reasoning in Astra 2.0 (Phase 6).
"""

import asyncio
from datetime import datetime
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from astra.actuators.briefing import BriefingActuator
from astra.brain.reasoning import ReasoningEngine
from astra.services.briefing import DailyBriefingService


class TestDailyBriefingService(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        # Mock Calendar
        self.mock_calendar = MagicMock()
        self.mock_calendar.get_today_schedule = AsyncMock(
            return_value={
                "status": "success",
                "events": [
                    {"summary": "Team Sync", "start": {"dateTime": "2026-11-30T10:00:00+05:30"}},
                    {"summary": "Product Review", "start": {"dateTime": "2026-11-30T15:00:00+05:30"}},
                ],
                "summary": "2 events scheduled for today.",
            }
        )

        # Mock Gmail
        self.mock_gmail = MagicMock()
        self.mock_gmail.list_unread = AsyncMock(
            return_value={
                "status": "success",
                "count": 3,
                "messages": [
                    {"from": "alice@example.com", "subject": "Quarterly Report"},
                    {"from": "alerts@github.com", "subject": "CI Build Passed"},
                ],
            }
        )

        # Mock Nixi
        self.mock_nixi = MagicMock()
        self.mock_nixi.get_todos = MagicMock(
            return_value=[
                {"id": 1, "title": "Review pull request #42", "completed": False},
                {"id": 2, "title": "Buy oat milk", "completed": False},
                {"id": 3, "title": "Done task", "completed": True},
            ]
        )
        self.mock_nixi.get_water = MagicMock(return_value={"count": 3, "goal": 8})

        # Mock Notifications
        self.mock_notifs = MagicMock()
        self.mock_notifs.list_notifications = MagicMock(
            return_value=[
                {"id": "n1", "title": "Server Alert", "body": "Disk at 85%", "priority": "high", "read": False},
            ]
        )
        self.mock_notifs.send_notification = AsyncMock(return_value={"status": "success"})

        # Mock System
        self.mock_system = MagicMock()
        self.mock_system.get_system_stats = MagicMock(
            return_value={
                "cpu_percent": 15.2,
                "memory": {"percent": 42.1},
                "battery": {"percent": 95, "power_plugged": True},
                "uptime": "3 days, 4 hours",
            }
        )
        self.mock_system.get_volume = AsyncMock(return_value={"volume_percent": 60})

        # Mock Desktop
        self.mock_desktop = MagicMock()
        self.mock_desktop.get_desktop_glance = AsyncMock(
            return_value={
                "active_window": {"title": "VS Code", "class": "code"},
                "active_workspace": {"name": "1"},
                "media": {"playback_status": "Playing", "title": "Midnight City", "artist": "M83"},
            }
        )

        # Mock Memory
        self.mock_memory = MagicMock()
        self.mock_memory.get_profile = AsyncMock(return_value={"name": "Kartik"})

        # Mock Voice
        self.mock_voice = MagicMock()
        self.mock_voice.speak = AsyncMock(return_value=True)

        self.service = DailyBriefingService(
            calendar_service=self.mock_calendar,
            gmail_service=self.mock_gmail,
            nixi_service=self.mock_nixi,
            notification_manager=self.mock_notifs,
            system_control=self.mock_system,
            desktop_manager=self.mock_desktop,
            memory_service=self.mock_memory,
            voice_pipeline=self.mock_voice,
        )

    async def test_compile_briefing_full(self):
        res = await self.service.compile_briefing()
        self.assertEqual(res["status"], "success")

        # Greeting & user name
        self.assertIn("Kartik", res["greeting"])
        self.assertIn("data", res)

        # Calendar
        cal = res["data"]["calendar"]
        self.assertEqual(cal["count"], 2)
        self.assertEqual(cal["events"][0]["summary"], "Team Sync")

        # Email
        mail = res["data"]["email"]
        self.assertEqual(mail["unread_count"], 3)
        self.assertEqual(mail["messages"][0]["subject"], "Quarterly Report")

        # Tasks
        tasks = res["data"]["tasks"]
        self.assertEqual(tasks["pending_count"], 2)
        self.assertEqual(tasks["todos"][0]["title"], "Review pull request #42")

        # Notifications
        notifs = res["data"]["notifications"]
        self.assertEqual(notifs["unread_count"], 1)
        self.assertEqual(notifs["high_priority_count"], 1)

        # System
        sys_data = res["data"]["system"]
        self.assertEqual(sys_data["cpu_percent"], 15.2)
        self.assertIn("95%", sys_data["battery"])

        # Desktop
        desk = res["data"]["desktop"]
        self.assertEqual(desk["active_window"], "VS Code")
        self.assertIn("Midnight City", desk["now_playing"])

        # Markdown representation
        md = res["markdown"]
        self.assertIn("Team Sync", md)
        self.assertIn("Quarterly Report", md)
        self.assertIn("Review pull request #42", md)
        self.assertIn("Disk at 85%", md)
        self.assertIn("Midnight City", md)

        # Spoken representation
        spoken = res["spoken"]
        self.assertIn("Team Sync", spoken)
        self.assertIn("unread email", spoken)
        self.assertIn("Review pull request #42", spoken)

    async def test_compile_briefing_graceful_fallbacks(self):
        # Service with no external subsystems initialized
        empty_service = DailyBriefingService()
        res = await empty_service.compile_briefing()

        self.assertEqual(res["status"], "success")
        self.assertIn("calendar", res["data"])
        self.assertIn("email", res["data"])
        self.assertIn("tasks", res["data"])
        self.assertIn("markdown", res)
        self.assertIn("spoken", res)

    async def test_schedule_management(self):
        # Enable schedule
        res = self.service.set_schedule(enabled=True, schedule_time="07:45", auto_announce=True)
        self.assertTrue(res["schedule_enabled"])
        self.assertEqual(res["scheduled_time"], "07:45")
        self.assertTrue(res["auto_announce"])
        self.assertTrue(res["is_running"])

        # Query status
        status = self.service.get_schedule_status()
        self.assertTrue(status["schedule_enabled"])

        # Disable schedule
        res_dis = self.service.set_schedule(enabled=False)
        self.assertFalse(res_dis["schedule_enabled"])
        self.assertFalse(res_dis["is_running"])


class TestBriefingActuator(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.mock_service = MagicMock(spec=DailyBriefingService)
        self.mock_service.compile_briefing = AsyncMock(
            return_value={
                "status": "success",
                "markdown": "# Morning Briefing\nAll clear.",
                "spoken": "Good morning. All clear.",
                "data": {"greeting": "Good morning"},
            }
        )
        self.mock_service.set_schedule = MagicMock(
            return_value={"status": "success", "schedule_enabled": True, "scheduled_time": "08:00"}
        )
        self.mock_service.get_schedule_status = MagicMock(
            return_value={"schedule_enabled": True, "scheduled_time": "08:00"}
        )
        self.mock_service.voice = None

        self.actuator = BriefingActuator(service=self.mock_service)

    async def test_actuator_generate_formats(self):
        # Default markdown
        res_md = await self.actuator.execute("generate", {"format": "markdown"})
        self.assertEqual(res_md["status"], "success")
        self.assertEqual(res_md["format"], "markdown")
        self.assertIn("Morning Briefing", res_md["summary"])

        # Spoken format
        res_spk = await self.actuator.execute("generate", {"format": "spoken"})
        self.assertEqual(res_spk["status"], "success")
        self.assertEqual(res_spk["format"], "spoken")
        self.assertIn("All clear.", res_spk["summary"])

        # JSON format
        res_json = await self.actuator.execute("generate", {"format": "json"})
        self.assertEqual(res_json["status"], "success")
        self.assertEqual(res_json["format"], "json")
        self.assertEqual(res_json["data"]["greeting"], "Good morning")

    async def test_actuator_schedule_and_status(self):
        res_sched = await self.actuator.execute("schedule", {"schedule_time": "08:00"})
        self.assertEqual(res_sched["status"], "success")
        self.mock_service.set_schedule.assert_called_with(enabled=True, schedule_time="08:00", auto_announce=False)

        res_stat = await self.actuator.execute("status", {})
        self.assertTrue(res_stat["schedule_enabled"])

        res_cancel = await self.actuator.execute("cancel", {})
        self.mock_service.set_schedule.assert_called_with(enabled=False)


class TestReasoningBriefingSelection(unittest.TestCase):
    def setUp(self):
        self.engine = ReasoningEngine(llm_provider=MagicMock(), security_gateway=MagicMock())

    def test_briefing_tool_selection_queries(self):
        test_queries = [
            "give me my daily briefing",
            "what's on my morning briefing?",
            "what does my daily overview look like?",
            "brief me on today",
            "give me a summary of my day",
            "show my agenda for today",
        ]
        for q in test_queries:
            tools = self.engine.select_tools_for_turn(q)
            self.assertIsNotNone(tools, f"Expected tool selection for: {q}")
            tool_names = [t["function"]["name"] for t in tools]
            self.assertIn("briefing_control", tool_names, f"Expected 'briefing_control' for '{q}'")


if __name__ == "__main__":
    unittest.main()
