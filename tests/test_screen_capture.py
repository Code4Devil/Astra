"""
Automated Unit Tests for ScreenCaptureEngine and Working Memory Context.
"""

import asyncio
import io
import time
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

from astra.events.bus import AsyncEventBus
from astra.events.events import ScreenContextUpdated, WindowChanged
from astra.perception.privacy import PrivacyGuard
from astra.perception.screen import ScreenCaptureEngine, ScreenContextRecord


class TestScreenCaptureEngine(unittest.IsolatedAsyncioTestCase):
    """Verifies RAM-only screen capture, privacy suppression, and TTL context retention."""

    async def asyncSetUp(self):
        self.bus = AsyncEventBus(max_queue_size=50)
        self.privacy = PrivacyGuard()
        self.engine = ScreenCaptureEngine(
            event_bus=self.bus,
            privacy_guard=self.privacy,
            context_ttl_seconds=1.0,  # Short TTL for test
            max_context_history=5,
        )

    def _generate_mock_frame_bytes(self, text: str = "Astra Test Frame") -> bytes:
        """Generates a small in-memory PNG byte stream."""
        img = Image.new("RGB", (100, 30), color=(255, 255, 255))
        d = ImageDraw.Draw(img)
        d.text((5, 5), text, fill=(0, 0, 0))
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()

    async def test_blacklisted_window_suppression(self):
        """Ensures blacklisted windows are never screenshotted or OCR'd."""
        received_events = []
        self.bus.subscribe(ScreenContextUpdated, lambda e: received_events.append(e))

        with patch.object(self.engine, "capture_frame_ram") as mock_cap, \
             patch.object(self.engine, "perform_ocr") as mock_ocr:

            rec = await self.engine.process_screen_change(
                window_class="Bitwarden",
                window_title="My Secret Vault",
            )

            # Neither capture nor OCR should have been executed
            mock_cap.assert_not_called()
            mock_ocr.assert_not_called()

            self.assertTrue(rec.is_sensitive)
            self.assertIn("PROTECTED", rec.extracted_text)

        history = self.bus.get_history()
        self.assertTrue(any(e.extracted_text == "[REDACTED]" for e in history if isinstance(e, ScreenContextUpdated)))

    async def test_ram_capture_and_ocr_processing(self):
        """Verifies successful in-memory capture, OCR text extraction, and token redaction."""
        mock_png = self._generate_mock_frame_bytes()
        raw_ocr = "Welcome to project. Key: sk-1234567890abcdef1234567890."

        with patch.object(self.engine, "capture_frame_ram", return_value=mock_png), \
             patch.object(self.engine, "perform_ocr", return_value=raw_ocr):

            rec = await self.engine.process_screen_change(
                window_class="code",
                window_title="workspace/main.py",
            )

            self.assertEqual(rec.window_class, "code")
            self.assertFalse(rec.is_sensitive)
            # Verify secret token was scrubbed by PrivacyGuard
            self.assertNotIn("sk-1234567890abcdef1234567890", rec.extracted_text)
            self.assertIn("[OPENAI_KEY_REDACTED]", rec.extracted_text)

    async def test_context_retention_ttl_pruning(self):
        """Verifies that expired working memory screen contexts are automatically pruned."""
        # Add an entry with simulated old timestamp
        old_rec = ScreenContextRecord(
            window_class="terminal",
            extracted_text="Old command output",
            timestamp=time.time() - 2.0,  # Older than 1.0s TTL
        )
        self.engine._history.append(old_rec)

        new_rec = ScreenContextRecord(
            window_class="browser",
            extracted_text="Current web page",
            timestamp=time.time(),
        )
        self.engine._history.append(new_rec)

        self.assertEqual(len(self.engine._history), 2)
        # Calling get_latest_context should prune the expired entry
        latest = self.engine.get_latest_context()
        self.assertIsNotNone(latest)
        self.assertEqual(latest.window_class, "browser")
        self.assertEqual(len(self.engine._history), 1)

    async def test_on_window_changed_event_integration(self):
        """Ensures publishing WindowChanged event triggers screen capture engine."""
        mock_png = self._generate_mock_frame_bytes()
        with patch.object(self.engine, "capture_frame_ram", return_value=mock_png), \
             patch.object(self.engine, "perform_ocr", return_value="Active Code Editor"):

            event = WindowChanged(
                window_class="vscodium",
                title="Astra/README.md",
                workspace_id=2,
            )
            await self.engine.on_window_changed(event)

            latest = self.engine.get_latest_context()
            self.assertIsNotNone(latest)
            self.assertEqual(latest.window_class, "vscodium")
            self.assertEqual(latest.extracted_text, "Active Code Editor")


if __name__ == "__main__":
    unittest.main()
