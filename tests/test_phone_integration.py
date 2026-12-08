"""
Unit Tests for Astra 2.0 Android Phone & KDE Connect Integration.

Tests:
- KDEConnectClient device discovery, reachability, and battery inspection
- ContactsManager VCard parsing, normalization, and phone number resolution
- SMSManager message dispatching and listing
- CallManager incoming/missed call signal dispatch and dialer triggering
- PhoneActuator execution with SecurityGateway tiering (Tier 0 read vs Tier 2 send)
- IntegrationManager registration and lifecycle
"""

import asyncio
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from astra.actuators.phone import PhoneActuator
from astra.brain.tools.schemas import get_tool_security_tier
from astra.events.bus import AsyncEventBus
from astra.events.events import IncomingCallReceived, MissedCallReceived
from astra.integrations.manager import IntegrationManager
from astra.integrations.phone.calls import CallManager
from astra.integrations.phone.client import KDEConnectClient
from astra.integrations.phone.contacts import ContactsManager, normalize_number
from astra.integrations.phone.service import PhoneIntegrationService
from astra.integrations.phone.sms import SMSManager
from astra.config.settings import AstraSettings
from astra.security.gateway import SecurityGateway


class TestPhoneIntegration(unittest.IsolatedAsyncioTestCase):
    """Test suite covering Android Phone & KDE Connect integration."""

    async def asyncSetUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp_dir.name)
        self.bus = AsyncEventBus()
        await self.bus.start()

    async def asyncTearDown(self):
        await self.bus.stop()
        self.tmp_dir.cleanup()

    # --------------------------------------------------------------------------
    # 1. ContactsManager Tests
    # --------------------------------------------------------------------------
    def test_normalize_number(self):
        self.assertEqual(normalize_number("+91-98765-43210"), "+919876543210")
        self.assertEqual(normalize_number("(555) 123-4567"), "5551234567")
        self.assertEqual(normalize_number("+1 (800) 555-0199"), "+18005550199")
        self.assertEqual(normalize_number(""), "")

    def test_contact_lookup_and_resolution(self):
        # Keep the resolver hermetic: never read the developer's real phone book.
        mgr = ContactsManager(data_dir=self.data_dir, vcard_dir=self.data_dir / "vcards")
        mgr.add_contact("Mom", "+919876543210")
        mgr.add_contact("Rahul Sharma", "9812345678")

        # Exact match
        self.assertEqual(mgr.resolve_phone_number("Mom"), "+919876543210")
        self.assertEqual(mgr.resolve_phone_number("mom"), "+919876543210")

        # Substring match
        self.assertEqual(mgr.resolve_phone_number("Rahul"), "9812345678")

        # Direct number pass-through
        self.assertEqual(mgr.resolve_phone_number("+919999999999"), "+919999999999")

        # Reverse lookup (number to name)
        self.assertEqual(mgr.resolve_caller_name("+919876543210"), "Mom")
        self.assertEqual(mgr.resolve_caller_name("9812345678"), "Rahul Sharma")
        self.assertEqual(mgr.resolve_caller_name("1112223334"), "1112223334")

    def test_vcard_parsing(self):
        mgr = ContactsManager(data_dir=self.data_dir)
        vcard_path = self.data_dir / "test_contact.vcf"
        vcard_path.write_text(
            "BEGIN:VCARD\n"
            "VERSION:3.0\n"
            "FN:Dr. Smith\n"
            "TEL;TYPE=CELL:+1234567890\n"
            "END:VCARD\n",
            encoding="utf-8",
        )
        mgr._parse_vcard_file(vcard_path)
        self.assertEqual(mgr.resolve_phone_number("Dr. Smith"), "+1234567890")

    # --------------------------------------------------------------------------
    # 2. KDEConnectClient Tests
    # --------------------------------------------------------------------------
    @patch("shutil.which")
    @patch("subprocess.run")
    async def test_client_list_devices(self, mock_run, mock_which):
        mock_which.return_value = "/usr/bin/kdeconnect-cli"

        # Mock `kdeconnect-cli -l` (all paired) and `kdeconnect-cli -a` (reachable)
        mock_all = MagicMock()
        mock_all.returncode = 0
        mock_all.stdout = "- Pixel 7 Pro: dev12345 (paired and reachable)\n- Samsung Tab: dev67890 (paired)\n"

        mock_avail = MagicMock()
        mock_avail.returncode = 0
        mock_avail.stdout = "- Pixel 7 Pro: dev12345 (paired and reachable)\n"

        mock_run.side_effect = [mock_all, mock_avail]

        client = KDEConnectClient()
        devices = await client.list_devices()

        self.assertEqual(len(devices), 2)
        dev1 = devices[0]
        self.assertEqual(dev1["name"], "Pixel 7 Pro")
        self.assertEqual(dev1["id"], "dev12345")
        self.assertTrue(dev1["is_reachable"])
        self.assertTrue(dev1["is_paired"])

        dev2 = devices[1]
        self.assertEqual(dev2["name"], "Samsung Tab")
        self.assertFalse(dev2["is_reachable"])

    @patch("shutil.which")
    @patch("subprocess.run")
    async def test_ring_phone(self, mock_run, mock_which):
        mock_which.return_value = "/usr/bin/kdeconnect-cli"
        mock_res = MagicMock(returncode=0, stdout="", stderr="")
        mock_run.return_value = mock_res

        client = KDEConnectClient()
        with patch.object(client, "get_active_device", AsyncMock(return_value={"id": "dev123", "name": "Pixel"})):
            res = await client.ring_phone()
            self.assertEqual(res["status"], "success")
            self.assertIn("Ringing Pixel", res["message"])

    # --------------------------------------------------------------------------
    # 3. SMSManager Tests
    # --------------------------------------------------------------------------
    @patch("shutil.which")
    @patch("subprocess.run")
    async def test_send_sms(self, mock_run, mock_which):
        mock_which.return_value = "/usr/bin/kdeconnect-cli"
        mock_res = MagicMock(returncode=0, stdout="", stderr="")
        mock_run.return_value = mock_res

        contacts = ContactsManager(data_dir=self.data_dir)
        contacts.add_contact("Rahul", "+919876543210")

        sms = SMSManager(contacts=contacts)
        res = await sms.send_sms("dev123", "Rahul", "I will be late by 15 mins.")

        self.assertEqual(res["status"], "success")
        self.assertEqual(res["recipient"], "Rahul")
        self.assertEqual(res["phone_number"], "+919876543210")
        mock_run.assert_called_once()
        args = mock_run.call_args[0][0]
        self.assertIn("--send-sms", args)
        self.assertIn("I will be late by 15 mins.", args)
        self.assertIn("+919876543210", args)

    # --------------------------------------------------------------------------
    # 4. CallManager & EventBus Tests
    # --------------------------------------------------------------------------
    async def test_call_received_signals(self):
        contacts = ContactsManager(data_dir=self.data_dir)
        contacts.add_contact("Mom", "+919876543210")
        call_mgr = CallManager(event_bus=self.bus, contacts=contacts)

        incoming_events = []
        missed_events = []
        self.bus.subscribe(IncomingCallReceived, lambda evt: incoming_events.append(evt))
        self.bus.subscribe(MissedCallReceived, lambda evt: missed_events.append(evt))

        # Test incoming call signal
        await call_mgr.handle_call_signal("incoming", "+919876543210")
        await asyncio.sleep(0.05)
        self.assertEqual(len(incoming_events), 1)
        self.assertEqual(incoming_events[0].caller_name, "Mom")
        self.assertEqual(incoming_events[0].phone_number, "+919876543210")

        # Test missed call signal
        await call_mgr.handle_call_signal("missed", "+919876543210")
        await asyncio.sleep(0.05)
        self.assertEqual(len(missed_events), 1)
        self.assertEqual(missed_events[0].caller_name, "Mom")

    async def test_unsupported_call_actions_honesty(self):
        call_mgr = CallManager(event_bus=self.bus)
        ans_res = await call_mgr.answer_call()
        self.assertEqual(ans_res["status"], "unsupported")
        self.assertIn("Android OS permissions", ans_res["message"])

        hang_res = await call_mgr.hangup_call()
        self.assertEqual(hang_res["status"], "unsupported")
        self.assertIn("Android OS permissions", hang_res["message"])

    # --------------------------------------------------------------------------
    # 5. Security Gateway & PhoneActuator Tiering Tests
    # --------------------------------------------------------------------------
    def test_security_tier_classification(self):
        # Read-only actions must be Tier 0 (auto-cleared)
        self.assertEqual(get_tool_security_tier("phone_control", {"action": "get_status"}), 0)
        self.assertEqual(get_tool_security_tier("phone_control", {"action": "list_messages"}), 0)
        self.assertEqual(get_tool_security_tier("phone_control", {"action": "find_contact"}), 0)
        self.assertEqual(get_tool_security_tier("phone_control", {"action": "ring_phone"}), 0)

        # Sensitive external side-effects must be Tier 2 (strict human confirmation)
        self.assertEqual(
            get_tool_security_tier("phone_control", {"action": "send_sms", "recipient": "Mom", "message": "Hi"}),
            2,
        )
        self.assertEqual(
            get_tool_security_tier("phone_control", {"action": "initiate_call", "recipient": "Mom"}),
            2,
        )

    async def test_security_gateway_challenge_for_sms(self):
        settings = AstraSettings()
        settings.security.auto_confirm_phone = False
        gateway = SecurityGateway(event_bus=self.bus, settings=settings)

        # 1. Tier 0 get_status should auto-authorize immediately
        approved, _ = await gateway.evaluate_and_authorize("phone_control", {"action": "get_status"})
        self.assertTrue(approved)

        # 2. Tier 2 send_sms requires human approval (suspended challenge)
        ch_task = asyncio.create_task(
            gateway.evaluate_and_authorize(
                "phone_control",
                {"action": "send_sms", "recipient": "Rahul", "message": "Hello!"},
            )
        )
        await asyncio.sleep(0.05)
        pending = gateway.list_pending_challenges()
        self.assertEqual(len(pending), 1)
        ch_id = pending[0]["challenge_id"]
        self.assertIn("Send SMS message to 'Rahul'", pending[0]["risk_reason"])

        # Approve challenge
        nonce = pending[0]["nonce"]
        gateway.resolve_challenge(ch_id, approved=True, nonce=nonce)
        res_approved, reason = await ch_task
        self.assertTrue(res_approved)
        self.assertIn("user approval", reason.lower())

    # --------------------------------------------------------------------------
    # 6. IntegrationManager Lifecycle Tests
    # --------------------------------------------------------------------------
    async def test_integration_manager_lifecycle(self):
        manager = IntegrationManager(event_bus=self.bus)
        phone_svc = PhoneIntegrationService(event_bus=self.bus)
        manager.register(phone_svc)

        self.assertIsNotNone(manager.get("phone"))

        with patch.object(phone_svc.client, "get_active_device", AsyncMock(return_value={"id": "dev1", "name": "Phone", "is_reachable": True})):
            results = await manager.initialize_all()
            self.assertTrue(results.get("phone"))
            self.assertTrue(phone_svc.is_initialized)

            health = await manager.get_all_health()
            self.assertIn("phone", health)
            self.assertEqual(health["phone"]["integration"], "phone")

            await manager.shutdown_all()
            self.assertFalse(manager.is_running)

    # --------------------------------------------------------------------------
    # 7. SMS Parsing and Tool Selection Tests
    # --------------------------------------------------------------------------
    def test_phone_tool_selection_queries(self):
        from astra.brain.reasoning import ReasoningEngine
        engine = ReasoningEngine(llm_provider=MagicMock(), security_gateway=MagicMock())

        queries = [
            "check the SMS in my phone is anything",
            "read my latest text messages",
            "do I have any new SMS?",
            "What is my phone status?",
            "Check my phone battery",
            "Ring my phone",
            "call Rahul",
            "send a message to mom saying I'm on the way",
        ]
        for q in queries:
            tools = engine.select_tools_for_turn(q)
            self.assertIsNotNone(tools, f"Tools should be selected for query: '{q}'")
            tool_names = [t["function"]["name"] for t in tools]
            self.assertIn("phone_control", tool_names, f"'phone_control' must be selected for query: '{q}'")

    async def test_sms_list_messages_summary(self):
        contacts = ContactsManager(data_dir=self.data_dir)
        contacts.add_contact("Alice", "+15551234567")

        sms = SMSManager(contacts=contacts)
        # Empty messages return graceful summary without hallucination
        with patch("dbus_fast.aio.MessageBus.connect", side_effect=Exception("D-Bus not running in unit test")):
            res = await sms.list_messages(device_id="dev123")
            self.assertEqual(res["status"], "success")
            self.assertEqual(res["count"], 0)
            self.assertIn("no new or unread SMS", res["summary"])

    # --------------------------------------------------------------------------
    # 8. Termux Hands-Free Dialing Tests
    # --------------------------------------------------------------------------
    async def test_termux_hands_free_dialing(self):
        from astra.integrations.phone.termux import TermuxClient
        termux = TermuxClient()

        # Mock probe_connection and execute_termux_command
        with patch.object(termux, "probe_connection", AsyncMock(return_value=True)), \
             patch.object(termux, "execute_termux_command", AsyncMock(return_value={"status": "success", "stdout": "", "stderr": ""})) as mock_exec:
            res = await termux.initiate_call("192.168.43.1", "+919876543210")
            self.assertEqual(res["status"], "success")
            self.assertEqual(res["method"], "termux_automated")
            self.assertEqual(res["phone_number"], "+919876543210")
            mock_exec.assert_called_once_with("192.168.43.1", "termux-telephony-call '+919876543210'")

    async def test_call_manager_routes_to_termux_when_live(self):
        from astra.integrations.phone.termux import TermuxClient
        contacts = ContactsManager(data_dir=self.data_dir)
        contacts.add_contact("John", "+1234567890")

        termux = TermuxClient()
        kde_client = MagicMock()
        kde_client.get_device_ip = AsyncMock(return_value="192.168.43.1")

        call_mgr = CallManager(contacts=contacts, termux=termux, kde_client=kde_client)

        with patch.object(termux, "probe_connection", AsyncMock(return_value=True)), \
             patch.object(termux, "initiate_call", AsyncMock(return_value={"status": "success", "method": "termux_automated"})):
            res = await call_mgr.initiate_call("dev123", "John")
            self.assertEqual(res["status"], "success")
            self.assertEqual(res["method"], "termux_automated")
            self.assertEqual(res["phone_number"], "+1234567890")
            self.assertIn("hands-free through your phone SIM", res["message"])


if __name__ == "__main__":
    unittest.main()
