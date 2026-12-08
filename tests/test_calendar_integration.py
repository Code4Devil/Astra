"""
Unit Tests for Google Calendar Integration in Astra 2.0.

Tests:
1. GoogleCalendarAuth: discovery, configuration checks, and token lifecycle.
2. CalendarDateTimeParser: natural language parsing, ISO formatting, and speech output.
3. GoogleCalendarClient: async API call execution with mocked Google discovery resource.
4. GoogleCalendarService: status, agenda queries, event creation, update, and deletion.
5. CalendarActuator: dispatching and argument validation.
6. Security Tiering: Tier 0 reads, Tier 1 mutations, Tier 2 deletions via SecurityGateway.
7. Reasoning Engine Tool Selection: matching calendar and schedule queries.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, time, timedelta
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from astra.actuators.calendar import CalendarActuator
from astra.brain.tools.schemas import get_tool_security_tier
from astra.config.settings import AstraSettings
from astra.events.bus import AsyncEventBus
from astra.integrations.calendar.auth import GoogleCalendarAuth
from astra.integrations.calendar.client import GoogleCalendarClient
from astra.integrations.calendar.parser import CalendarDateTimeParser, get_local_timezone
from astra.integrations.calendar.service import GoogleCalendarService
from astra.security.gateway import SecurityGateway


class TestGoogleCalendarIntegration(unittest.IsolatedAsyncioTestCase):
    """
    Test suite verifying all components of Astra Google Calendar integration.
    """

    async def asyncSetUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp_dir.name)
        self.cred_path = self.data_dir / "google_calendar_credentials.json"
        self.token_path = self.data_dir / "google_calendar_token.json"
        self.bus = AsyncEventBus()
        self.parser = CalendarDateTimeParser()

    async def asyncTearDown(self):
        self.tmp_dir.cleanup()

    # --------------------------------------------------------------------------
    # 1. Auth Lifecycle Tests
    # --------------------------------------------------------------------------
    def test_auth_configuration_and_token(self):
        auth = GoogleCalendarAuth(
            credentials_path=self.cred_path,
            token_path=self.token_path,
        )
        self.assertFalse(auth.is_configured())
        self.assertFalse(auth.is_authenticated())

        # Write dummy credentials
        self.cred_path.write_text(json.dumps({
            "installed": {
                "client_id": "test-client-id.apps.googleusercontent.com",
                "client_secret": "test-secret",
                "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                "token_uri": "https://oauth2.googleapis.com/token",
            }
        }))
        self.assertTrue(auth.is_configured())

        # Revoke token when nonexistent
        rev_res = auth.revoke()
        self.assertEqual(rev_res["status"], "success")

    # --------------------------------------------------------------------------
    # 2. DateTime and Schedule NLP Parser Tests
    # --------------------------------------------------------------------------
    def test_parser_schedule_ranges(self):
        tz = get_local_timezone()
        now = datetime.now(tz)

        # Today range
        s_today, e_today = self.parser.parse_time_range("today")
        self.assertEqual(s_today.date(), now.date())
        self.assertEqual(s_today.time(), time.min)
        self.assertEqual(e_today.date(), now.date())

        # Tomorrow range
        s_tom, e_tom = self.parser.parse_time_range("tomorrow")
        self.assertEqual(s_tom.date(), now.date() + timedelta(days=1))
        self.assertEqual(e_tom.date(), now.date() + timedelta(days=1))

        # This week range
        s_week, e_week = self.parser.parse_time_range("this week")
        self.assertLessEqual(s_week.date(), now.date())
        self.assertGreaterEqual(e_week.date(), now.date())

    def test_parser_event_timing(self):
        # Specific time tomorrow
        s_dt, e_dt = self.parser.parse_event_timing("tomorrow at 3 PM", duration_minutes=45)
        self.assertEqual(s_dt.hour, 15)
        self.assertEqual(s_dt.minute, 0)
        self.assertEqual(e_dt, s_dt + timedelta(minutes=45))

        # Event speech formatting
        ev = {
            "summary": "AI Standup",
            "start": {"dateTime": "2026-11-30T10:00:00+05:30"},
        }
        speech = self.parser.format_event_for_speech(ev)
        self.assertIn("AI Standup", speech)
        self.assertIn("10:00 AM", speech)

    # --------------------------------------------------------------------------
    # 3. Google Calendar API Client Tests (Mocked API Resource)
    # --------------------------------------------------------------------------
    async def test_client_crud_operations(self):
        mock_auth = MagicMock(spec=GoogleCalendarAuth)
        mock_auth.get_credentials.return_value = MagicMock(valid=True)

        client = GoogleCalendarClient(auth=mock_auth)

        # Mock Google resource service
        mock_svc = MagicMock()
        client._service = mock_svc

        # 1. list_events
        mock_events = mock_svc.events.return_value
        mock_events.list.return_value.execute.return_value = {
            "items": [
                {"id": "ev_1", "summary": "Project Sync", "start": {"dateTime": "2026-11-29T16:00:00+05:30"}}
            ]
        }
        events = await client.list_events()
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["id"], "ev_1")

        # 2. create_event
        mock_events.insert.return_value.execute.return_value = {
            "id": "ev_new",
            "summary": "Doctor Appointment",
            "htmlLink": "https://calendar.google.com/event?eid=ev_new",
        }
        start_t = datetime.now()
        end_t = start_t + timedelta(hours=1)
        created = await client.create_event(
            summary="Doctor Appointment",
            start_time=start_t,
            end_time=end_t,
        )
        self.assertEqual(created["id"], "ev_new")

        # 3. patch_event
        mock_events.patch.return_value.execute.return_value = {
            "id": "ev_1",
            "summary": "Rescheduled Project Sync",
        }
        patched = await client.patch_event(event_id="ev_1", patch_data={"summary": "Rescheduled Project Sync"})
        self.assertEqual(patched["summary"], "Rescheduled Project Sync")

        # 4. delete_event
        mock_events.delete.return_value.execute.return_value = {}
        deleted = await client.delete_event(event_id="ev_1")
        self.assertTrue(deleted)

    # --------------------------------------------------------------------------
    # 4. GoogleCalendarService Tests
    # --------------------------------------------------------------------------
    async def test_service_unauthorized_state(self):
        mock_auth = MagicMock(spec=GoogleCalendarAuth)
        mock_auth.is_configured.return_value = False
        mock_auth.is_authenticated.return_value = False
        mock_auth.credentials_path = Path("/dummy/credentials.json")

        svc = GoogleCalendarService(auth=mock_auth)
        status = await svc.get_status()
        self.assertEqual(status["status"], "not_configured")

        # Queries when unauthorized
        sched = await svc.get_today_schedule()
        self.assertEqual(sched["status"], "unauthorized")

        create_res = await svc.create_event(summary="Test", start_time="today at 5 PM")
        self.assertEqual(create_res["status"], "unauthorized")

    async def test_service_authorized_agenda_and_crud(self):
        mock_auth = MagicMock(spec=GoogleCalendarAuth)
        mock_auth.is_configured.return_value = True
        mock_auth.is_authenticated.return_value = True

        mock_client = AsyncMock(spec=GoogleCalendarClient)
        mock_client.get_calendar_info.return_value = {
            "id": "kartik@example.com",
            "summary": "Kartik Grover",
            "timeZone": "Asia/Kolkata",
        }
        mock_client.list_events.return_value = [
            {
                "id": "ev_standup",
                "summary": "Daily Standup",
                "start": {"dateTime": "2026-11-29T10:00:00+05:30"},
                "end": {"dateTime": "2026-11-29T10:30:00+05:30"},
            }
        ]
        mock_client.create_event.return_value = {
            "id": "ev_created",
            "htmlLink": "https://calendar.google.com/ev_created",
        }
        mock_client.patch_event.return_value = {
            "id": "ev_standup",
            "summary": "Daily Standup - Moved",
        }
        mock_client.delete_event.return_value = True

        svc = GoogleCalendarService(auth=mock_auth, client=mock_client, parser=self.parser)

        # 1. get_status
        status = await svc.get_status()
        self.assertEqual(status["status"], "online")
        self.assertEqual(status["email"], "kartik@example.com")

        # 2. get_today_schedule
        today_sched = await svc.get_today_schedule()
        self.assertEqual(today_sched["status"], "success")
        self.assertEqual(today_sched["count"], 1)
        self.assertIn("Daily Standup", today_sched["summary"])

        # 3. create_event
        created = await svc.create_event(
            summary="Review PR",
            start_time="tomorrow at 4 PM",
            duration_minutes=30,
        )
        self.assertEqual(created["status"], "success")
        self.assertEqual(created["event_id"], "ev_created")
        self.assertIn("Review PR", created["message"])

        # 4. update_event by matching summary
        updated = await svc.update_event(
            summary="Standup",
            new_summary="Daily Standup - Moved",
            new_start_time="tomorrow at 11 AM",
        )
        self.assertEqual(updated["status"], "success")
        self.assertEqual(updated["summary"], "Daily Standup - Moved")

        # 5. delete_event by matching summary
        deleted = await svc.delete_event(summary="Standup")
        self.assertEqual(deleted["status"], "success")
        self.assertIn("Daily Standup", deleted["message"])

    # --------------------------------------------------------------------------
    # 5. CalendarActuator Tests
    # --------------------------------------------------------------------------
    async def test_calendar_actuator_dispatch(self):
        mock_svc = AsyncMock(spec=GoogleCalendarService)
        mock_svc.get_today_schedule.return_value = {"status": "success", "summary": "1 event today"}
        mock_svc.list_events.return_value = {"status": "success", "events": []}
        mock_svc.create_event.return_value = {"status": "success", "message": "Created event"}
        mock_svc.update_event.return_value = {"status": "success", "message": "Updated event"}
        mock_svc.delete_event.return_value = {"status": "success", "message": "Deleted event"}

        actuator = CalendarActuator(service=mock_svc)

        # Test get_today_schedule
        res = await actuator.execute("calendar_control", {"action": "get_today_schedule"})
        self.assertEqual(res["status"], "success")
        mock_svc.get_today_schedule.assert_called_once()

        # Test create_event
        res_create = await actuator.execute(
            "calendar_control",
            {"action": "create_event", "summary": "Meeting", "start_time": "tomorrow at 2 PM"},
        )
        self.assertEqual(res_create["status"], "success")
        mock_svc.create_event.assert_called_once()

        # Test validation error on missing title
        res_err = await actuator.execute("calendar_control", {"action": "create_event"})
        self.assertEqual(res_err["status"], "error")

    # --------------------------------------------------------------------------
    # 6. Security Gateway Tiering Tests
    # --------------------------------------------------------------------------
    async def test_security_tiering(self):
        # 1. Tier 0 read operations
        t0 = get_tool_security_tier("calendar_control", {"action": "get_today_schedule"})
        self.assertEqual(t0, 0)
        t0_list = get_tool_security_tier("calendar_control", {"action": "list_events"})
        self.assertEqual(t0_list, 0)

        # 2. Tier 1 mutation operations
        t1_create = get_tool_security_tier("calendar_control", {"action": "create_event"})
        self.assertEqual(t1_create, 1)
        t1_update = get_tool_security_tier("calendar_control", {"action": "update_event"})
        self.assertEqual(t1_update, 1)

        # 3. Tier 2 destructive delete operations
        t2_del = get_tool_security_tier("calendar_control", {"action": "delete_event"})
        self.assertEqual(t2_del, 2)

        # 4. Security Gateway enforcement
        settings = AstraSettings()
        settings.security.auto_confirm_calendar = False
        gateway = SecurityGateway(event_bus=self.bus, settings=settings)

        # Tier 0 auto-authorized
        appr, _ = await gateway.evaluate_and_authorize("calendar_control", {"action": "get_today_schedule"})
        self.assertTrue(appr)

        # Tier 2 delete requires approval
        del_task = asyncio.create_task(
            gateway.evaluate_and_authorize(
                "calendar_control",
                {"action": "delete_event", "summary": "Sprint Planning"},
            )
        )
        await asyncio.sleep(0.05)
        pending = gateway.list_pending_challenges()
        self.assertEqual(len(pending), 1)
        self.assertIn("Delete calendar event 'Sprint Planning'", pending[0]["risk_reason"])

        # Authorize challenge
        ch_id = pending[0]["challenge_id"]
        nonce = pending[0]["nonce"]
        gateway.resolve_challenge(ch_id, approved=True, nonce=nonce)
        approved_res, _ = await del_task
        self.assertTrue(approved_res)

    # --------------------------------------------------------------------------
    # 7. Reasoning Engine Tool Selection Tests
    # --------------------------------------------------------------------------
    def test_reasoning_tool_selection_for_calendar(self):
        from astra.brain.reasoning import ReasoningEngine

        mock_provider = MagicMock()
        mock_gateway = MagicMock(spec=SecurityGateway)
        engine = ReasoningEngine(llm_provider=mock_provider, security_gateway=mock_gateway)

        # Queries that should select calendar_control
        test_queries = [
            "What's on my schedule today?",
            "Do I have any meetings tomorrow?",
            "Schedule a meeting with Alice at 3 PM",
            "What is my agenda for this week?",
            "Add doctor appointment to my calendar",
            "Cancel my 4 PM meeting",
            "Show my Google calendar events",
        ]
        for q in test_queries:
            tools = engine.select_tools_for_turn(q)
            self.assertIsNotNone(tools, f"Failed selecting tools for '{q}'")
            tool_names = [t["function"]["name"] for t in tools]
            self.assertIn("calendar_control", tool_names, f"'calendar_control' missing for '{q}'")


if __name__ == "__main__":
    unittest.main()
