"""
Comprehensive Unit Tests for Google Gmail Integration in Astra 2.0.
"""

import asyncio
from pathlib import Path
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from astra.actuators.gmail import GmailActuator
from astra.brain.reasoning import ReasoningEngine
from astra.brain.tools.schemas import get_tool_security_tier
from astra.integrations.gmail.auth import GoogleGmailAuth
from astra.integrations.gmail.client import GoogleGmailClient
from astra.integrations.gmail.service import GoogleGmailService


class TestGoogleGmailAuth(unittest.TestCase):
    def test_configured_status(self):
        auth = GoogleGmailAuth(
            credentials_path=Path("/nonexistent/credentials.json"),
            token_path=Path("/nonexistent/token.json"),
        )
        self.assertFalse(auth.is_configured())
        self.assertFalse(auth.is_authenticated())

    def test_authenticated_status_with_mock_creds(self):
        auth = GoogleGmailAuth()
        mock_creds = MagicMock()
        mock_creds.valid = True
        with patch.object(auth, "get_credentials", return_value=mock_creds):
            self.assertTrue(auth.is_authenticated())


class TestGoogleGmailClient(unittest.IsolatedAsyncioTestCase):
    async def test_get_profile(self):
        client = GoogleGmailClient()
        mock_service = MagicMock()
        mock_service.users().getProfile(userId="me").execute.return_value = {
            "emailAddress": "kartikgrover2030@gmail.com",
            "messagesTotal": 1420,
            "threadsTotal": 980,
        }
        with patch.object(client, "_get_sync_service", return_value=mock_service):
            profile = await client.get_profile()
            self.assertEqual(profile["emailAddress"], "kartikgrover2030@gmail.com")
            self.assertEqual(profile["messagesTotal"], 1420)

    async def test_list_messages(self):
        client = GoogleGmailClient()
        mock_service = MagicMock()
        mock_service.users().messages().list(userId="me", q="is:unread", maxResults=5).execute.return_value = {
            "messages": [{"id": "msg123"}]
        }
        with patch.object(client, "_get_sync_service", return_value=mock_service), \
             patch.object(client, "_sync_get_message", return_value={
                 "id": "msg123",
                 "sender": "boss@company.com",
                 "subject": "Important update",
                 "date": "Today",
                 "snippet": "Please review this update",
                 "body": "Please review this update",
             }):
            msgs = await client.list_messages(query="is:unread", max_results=5)
            self.assertEqual(len(msgs), 1)
            self.assertEqual(msgs[0]["subject"], "Important update")


class TestGoogleGmailService(unittest.IsolatedAsyncioTestCase):
    async def test_get_status_unauthenticated(self):
        mock_auth = MagicMock()
        mock_auth.is_configured.return_value = True
        mock_auth.is_authenticated.return_value = False
        service = GoogleGmailService(auth=mock_auth)
        status = await service.get_status()
        self.assertEqual(status["status"], "offline")
        self.assertFalse(status["authenticated"])

    async def test_list_unread_emails(self):
        mock_auth = MagicMock()
        mock_auth.is_authenticated.return_value = True
        mock_client = AsyncMock()
        mock_client.list_messages.return_value = [
            {"id": "1", "sender": "HR", "subject": "Payroll processed", "date": "10:00 AM", "snippet": "Your payslip"}
        ]
        service = GoogleGmailService(auth=mock_auth, client=mock_client)
        res = await service.list_unread(limit=5)
        self.assertEqual(res["status"], "success")
        self.assertEqual(res["count"], 1)
        self.assertIn("Payroll processed", res["summary"])

    async def test_send_email(self):
        mock_auth = MagicMock()
        mock_auth.is_authenticated.return_value = True
        mock_client = AsyncMock()
        mock_client.send_message.return_value = {"id": "sent1"}
        service = GoogleGmailService(auth=mock_auth, client=mock_client)
        res = await service.send_email(to="friend@example.com", subject="Hello", body="Test message")
        self.assertEqual(res["status"], "success")
        self.assertEqual(res["recipient"], "friend@example.com")


class TestGmailActuator(unittest.IsolatedAsyncioTestCase):
    async def test_actuator_list_unread(self):
        mock_service = AsyncMock()
        mock_service.list_unread.return_value = {"status": "success", "count": 0, "messages": []}
        actuator = GmailActuator(service=mock_service)
        res = await actuator.execute("gmail_control", {"action": "list_unread"})
        self.assertEqual(res["status"], "success")
        mock_service.list_unread.assert_called_once()

    def test_security_tiers(self):
        # Reading emails is Tier 0 (safe/instant)
        self.assertEqual(get_tool_security_tier("gmail_control", {"action": "list_unread"}), 0)
        self.assertEqual(get_tool_security_tier("gmail_control", {"action": "read_email"}), 0)
        # Sending email is Tier 2 (destructive/outbound strict confirmation)
        self.assertEqual(get_tool_security_tier("gmail_control", {"action": "send_email"}), 2)


class TestGmailReasoningIntegration(unittest.TestCase):
    def test_reasoning_tool_selection(self):
        mock_provider = MagicMock()
        mock_gateway = MagicMock()
        engine = ReasoningEngine(llm_provider=mock_provider, security_gateway=mock_gateway)
        queries = [
            "Do I have any new emails in my inbox?",
            "Check my email please",
            "What emails arrived today?",
            "Read latest email from github",
            "Send an email to user@test.com",
        ]
        for q in queries:
            tools = engine.select_tools_for_turn(q)
            self.assertIsNotNone(tools, f"No tools selected for '{q}'")
            tool_names = [t["function"]["name"] for t in tools]
            self.assertIn("gmail_control", tool_names, f"'gmail_control' not found for '{q}'")


if __name__ == "__main__":
    unittest.main()
