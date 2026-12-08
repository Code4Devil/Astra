"""
Automated Unit Tests for Hyprland IPC State Listener.
"""

import unittest
from unittest.mock import MagicMock, patch

from astra.events.bus import AsyncEventBus
from astra.events.events import WindowChanged
from astra.perception.hyprland import HyprlandListener
from astra.perception.privacy import PrivacyGuard


class TestHyprlandListener(unittest.IsolatedAsyncioTestCase):
    """Verifies socket event parsing, privacy redaction, and event publication."""

    async def asyncSetUp(self):
        self.bus = AsyncEventBus(max_queue_size=50)
        self.privacy = PrivacyGuard()
        self.listener = HyprlandListener(
            event_bus=self.bus,
            privacy_guard=self.privacy,
        )

    async def test_parse_activewindow_normal(self):
        """Verifies parsing a standard activewindow socket line."""
        line = "activewindow>>kitty,fish /home/kartikgrover"
        event = self.listener.parse_event_line(line)

        self.assertIsNotNone(event)
        self.assertIsInstance(event, WindowChanged)
        self.assertEqual(event.window_class, "kitty")
        self.assertEqual(event.title, "fish /home/kartikgrover")
        self.assertEqual(event.workspace_id, 1)

    async def test_parse_activewindow_sensitive_blacklisted(self):
        """Verifies privacy redaction when activewindow is a password manager or private browser."""
        # 1. Blacklisted class
        line1 = "activewindow>>Bitwarden,Bitwarden Vault - Unlocked"
        event1 = self.listener.parse_event_line(line1)
        self.assertIsNotNone(event1)
        self.assertEqual(event1.window_class, "Bitwarden")
        self.assertIn("[REDACTED: PRIVATE WINDOW]", event1.title)

        # 2. Blacklisted title pattern
        line2 = "activewindow>>google-chrome,New Tab - Google Chrome (Incognito)"
        event2 = self.listener.parse_event_line(line2)
        self.assertIsNotNone(event2)
        self.assertEqual(event2.window_class, "google-chrome")
        self.assertIn("[REDACTED: PRIVATE WINDOW]", event2.title)

    async def test_parse_workspace(self):
        """Verifies workspace change event parsing and tracking."""
        line = "workspace>>3"
        event = self.listener.parse_event_line(line)
        self.assertIsNotNone(event)
        self.assertEqual(event.workspace_id, 3)
        self.assertEqual(self.listener._current_workspace, 3)

    async def test_parse_activewindowv2_with_query(self):
        """Verifies activewindowv2 event parsing using hyprctl query."""
        with patch.object(
            self.listener,
            "query_active_window",
            return_value={"class": "firefox", "title": "Astra 2.0 Docs", "pid": 12345},
        ):
            line = "activewindowv2>>0x55c91f42a100"
            event = self.listener.parse_event_line(line)
            self.assertIsNotNone(event)
            self.assertEqual(event.window_class, "firefox")
            self.assertEqual(event.title, "Astra 2.0 Docs")
            self.assertEqual(event.pid, 12345)
            self.assertEqual(event.address, "0x55c91f42a100")

    async def test_start_and_stop_lifecycle(self):
        """Ensures listener start and stop lifecycle manages background task cleanly."""
        self.assertFalse(self.listener.is_running)
        await self.listener.start()
        self.assertTrue(self.listener.is_running)
        await self.listener.stop()
        self.assertFalse(self.listener.is_running)


if __name__ == "__main__":
    unittest.main()
