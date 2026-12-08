"""Tests for the shared screenshot frame added to the existing screen engine."""

import struct
import time
import unittest
from unittest.mock import patch

from astra.perception.screen import ScreenCaptureEngine


def png_bytes(width=800, height=600):
    return (
        b"\x89PNG\r\n\x1a\n"
        + b"\x00\x00\x00\rIHDR"
        + struct.pack(">II", width, height)
        + b"\x08\x06\x00\x00\x00"
    )


class FakeBus:
    def __init__(self):
        self.events = []

    async def publish(self, event):
        self.events.append(event)


class TestScreenFrame(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.bus = FakeBus()
        self.engine = ScreenCaptureEngine(event_bus=self.bus, frame_ttl_seconds=30)

    def test_png_size(self):
        self.assertEqual(self.engine.png_size(png_bytes(1280, 720)), (1280, 720))
        self.assertEqual(self.engine.png_size(b"not a png"), (0, 0))

    async def test_capture_now_uses_existing_capture_and_stores_frame(self):
        with patch.object(self.engine, "capture_frame_ram", return_value=png_bytes(1920, 1080)) as capture:
            frame = await self.engine.capture_now(
                window_class="code",
                window_title="test.py",
                monitor="eDP-1",
                monitor_geometry={"name": "eDP-1", "scale": 1},
                force_ocr=True,
            )
        self.assertIsNotNone(frame)
        capture.assert_called_once_with(None, output="eDP-1")
        self.assertEqual((frame.width, frame.height), (1920, 1080))
        self.assertEqual(frame.monitor, "eDP-1")
        self.assertEqual(frame.monitor_geometry["name"], "eDP-1")
        self.assertEqual(frame.window_title, "test.py")
        self.assertIs(self.engine.get_latest_frame(5), frame)

    async def test_frame_expires(self):
        with patch.object(self.engine, "capture_frame_ram", return_value=png_bytes()):
            frame = await self.engine.capture_now(window_class="code")
        frame.timestamp = time.time() - 31
        self.assertIsNone(self.engine.get_latest_frame())

    async def test_frame_age_limit_is_stricter_than_ttl(self):
        with patch.object(self.engine, "capture_frame_ram", return_value=png_bytes()):
            frame = await self.engine.capture_now(window_class="code")
        frame.timestamp = time.time() - 3
        self.assertIsNone(self.engine.get_latest_frame(max_age_seconds=1.0))
        self.assertIsNotNone(self.engine.get_latest_frame(max_age_seconds=10.0))

    async def test_blacklisted_window_never_captured_or_stored(self):
        with patch.object(self.engine, "capture_frame_ram") as capture:
            frame = await self.engine.capture_now(
                window_class="bitwarden", window_title="Vault"
            )
        self.assertIsNone(frame)
        capture.assert_not_called()
        self.assertIsNone(self.engine.get_latest_frame())

    async def test_process_screen_change_updates_shared_frame(self):
        with patch.object(self.engine, "capture_frame_ram", return_value=png_bytes(1600, 900)), \
                patch.object(self.engine, "perform_ocr", return_value="Save  password: hunter2"):
            record = await self.engine.process_screen_change(
                window_class="code",
                window_title="editor",
                monitor="eDP-1",
                monitor_geometry={"name": "eDP-1", "scale": 1},
            )
        frame = self.engine.get_latest_frame(10)
        self.assertIsNotNone(frame)
        self.assertEqual((frame.width, frame.height), (1600, 900))
        self.assertEqual(frame.window_class, "code")
        self.assertIn("[REDACTED]", frame.extracted_text)
        self.assertEqual(frame.extracted_text, record.extracted_text)
        self.assertEqual(len(self.bus.events), 1)

    async def test_blacklisted_process_change_clears_previous_frame(self):
        with patch.object(self.engine, "capture_frame_ram", return_value=png_bytes()):
            await self.engine.capture_now(window_class="code")
        self.assertIsNotNone(self.engine.get_latest_frame())
        with patch.object(self.engine, "capture_frame_ram") as capture:
            await self.engine.process_screen_change(window_class="keepassxc", window_title="Vault")
        capture.assert_not_called()
        self.assertIsNone(self.engine.get_latest_frame())
