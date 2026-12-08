"""
Change-Triggered Screen Capture & Local OCR Engine for Astra 2.0.

Provides privacy-first visual desktop awareness:
- Captures frames strictly into RAM (never saved to persistent disk).
- Integrates with PrivacyGuard to block captures of blacklisted windows.
- Executes local OCR via Tesseract (or PIL/RapidOCR) in non-blocking thread executors.
- Maintains short-lived working memory context with automatic TTL expiration.
- Emits ScreenContextUpdated events onto the AsyncEventBus.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import shutil
import struct
import subprocess
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import List, Optional

from astra.events.bus import AsyncEventBus
from astra.events.events import ScreenContextUpdated, WindowChanged
from astra.perception.privacy import PrivacyGuard

logger = logging.getLogger(__name__)


@dataclass
class ScreenFrame:
    """One in-RAM screenshot with the metadata needed for visual control.

    Raw frames are retained only briefly (``frame_ttl_seconds``); the longer
    lived OCR/context history is unchanged. Frames for blacklisted windows are
    never stored.
    """

    image: bytes
    width: int
    height: int
    timestamp: float = field(default_factory=time.time)
    window_class: str = ""
    window_title: str = ""
    monitor: Optional[str] = None
    monitor_geometry: Optional[dict] = None
    frame_hash: str = ""
    extracted_text: str = ""

    def age(self) -> float:
        """Seconds since the frame was captured."""
        return max(0.0, time.time() - self.timestamp)

    def is_fresh(self, max_age_seconds: float) -> bool:
        return self.age() <= max(0.0, max_age_seconds)

    def to_dict(self, include_image: bool = False) -> dict:
        data = {
            "width": self.width,
            "height": self.height,
            "timestamp": self.timestamp,
            "age_seconds": round(self.age(), 3),
            "window_class": self.window_class,
            "window_title": self.window_title,
            "monitor": self.monitor,
            "monitor_geometry": self.monitor_geometry,
            "frame_hash": self.frame_hash,
            "extracted_text": self.extracted_text,
        }
        if include_image:
            data["image"] = self.image
        return data


@dataclass
class ScreenContextRecord:
    """In-memory representation of short-lived screen OCR context."""
    window_class: str
    extracted_text: str
    timestamp: float = field(default_factory=time.time)
    frame_hash: Optional[str] = None
    is_sensitive: bool = False

    def is_expired(self, ttl_seconds: float = 600.0) -> bool:
        """Returns True if the context has exceeded its retention TTL."""
        return (time.time() - self.timestamp) > ttl_seconds


class ScreenCaptureEngine:
    """
    Manages change-triggered screen capture, local OCR, and RAM context cache.
    """

    def __init__(
        self,
        event_bus: AsyncEventBus,
        privacy_guard: Optional[PrivacyGuard] = None,
        context_ttl_seconds: float = 600.0,  # 10 minutes default retention
        max_context_history: int = 10,
        frame_ttl_seconds: float = 30.0,
    ) -> None:
        self.bus = event_bus
        self.privacy_guard = privacy_guard or PrivacyGuard()
        self.context_ttl = context_ttl_seconds
        self.max_history = max_context_history
        self.frame_ttl = frame_ttl_seconds
        self._history: List[ScreenContextRecord] = []
        self._last_frame_hash: Optional[str] = None
        self._last_captured_class: str = ""
        self._latest_frame: Optional[ScreenFrame] = None
        self._lock = asyncio.Lock()

    def get_latest_context(self) -> Optional[ScreenContextRecord]:
        """Returns the most recent valid (unexpired) screen context record."""
        self._prune_expired()
        if self._history:
            return self._history[-1]
        return None

    def get_latest_frame(self, max_age_seconds: Optional[float] = None) -> Optional[ScreenFrame]:
        """Returns the latest in-RAM frame if it is still fresh.

        Raw frames expire after ``frame_ttl_seconds`` (default 30 s) so
        screenshots never accumulate; callers can also require a stricter age.
        """
        frame = self._latest_frame
        if frame is None:
            return None
        limit = self.frame_ttl if max_age_seconds is None else min(
            self.frame_ttl, max(0.0, max_age_seconds)
        )
        if frame.age() > self.frame_ttl:
            self._latest_frame = None
            return None
        if frame.age() > limit:
            return None
        return frame

    def get_recent_context_text(self, max_items: int = 3) -> str:
        """
        Returns a formatted summary of recent screen context for reasoning grounding.
        """
        self._prune_expired()
        if not self._history:
            return "No recent screen context available."

        recent = self._history[-max_items:]
        snippets = []
        for rec in recent:
            if rec.is_sensitive:
                snippets.append(f"[{rec.window_class}] (Screen content protected)")
            elif rec.extracted_text.strip():
                # Truncate overly long text snippets
                clean = rec.extracted_text.strip()
                if len(clean) > 300:
                    clean = clean[:300] + "..."
                snippets.append(f"[{rec.window_class}]: {clean}")
        return "\n".join(snippets) if snippets else "Screen context is empty."

    def _prune_expired(self) -> None:
        """Removes screen context records that exceed the TTL."""
        self._history = [rec for rec in self._history if not rec.is_expired(self.context_ttl)]

    @staticmethod
    def png_size(data: bytes) -> tuple[int, int]:
        """Reads PNG width/height from the IHDR chunk without a decoder."""
        if len(data) >= 24 and data[:8] == b"\x89PNG\r\n\x1a\n":
            width, height = struct.unpack(">II", data[16:24])
            return int(width), int(height)
        return 0, 0

    def capture_frame_ram(
        self, geometry: Optional[str] = None, output: Optional[str] = None
    ) -> Optional[bytes]:
        """
        Captures the screen or window geometry into an in-memory PNG buffer using grim.
        Strictly RAM-only: never creates or writes to a physical file.
        """
        if not shutil.which("grim"):
            logger.debug("grim not found on system; screen capture skipped.")
            return None

        cmd = ["grim"]
        if geometry:
            cmd.extend(["-g", geometry])
        if output:
            cmd.extend(["-o", output])
        cmd.append("-")  # Write PNG stream to stdout

        try:
            res = subprocess.run(
                cmd,
                capture_output=True,
                check=False,
                timeout=3.0,
            )
            if res.returncode == 0 and res.stdout:
                return res.stdout
            else:
                logger.debug("grim capture failed: %s", res.stderr.decode("utf-8", errors="replace"))
        except Exception as e:
            logger.debug("Exception during grim screen capture: %s", e)

        return None

    def perform_ocr(self, image_bytes: bytes) -> str:
        """
        Synchronous OCR extraction using local Tesseract via stdin/stdout.
        Executes in worker thread; never creates disk artifacts.
        """
        if not shutil.which("tesseract"):
            logger.debug("tesseract binary not found; OCR unavailable.")
            return ""

        try:
            res = subprocess.run(
                ["tesseract", "stdin", "stdout", "--oem", "1", "-l", "eng"],
                input=image_bytes,
                capture_output=True,
                check=False,
                timeout=8.0,
            )
            if res.returncode == 0 and res.stdout:
                return res.stdout.decode("utf-8", errors="replace").strip()
        except Exception as e:
            logger.debug("Tesseract OCR error: %s", e)

        return ""

    async def capture_now(
        self,
        window_class: str = "",
        window_title: str = "",
        geometry: Optional[str] = None,
        monitor: Optional[str] = None,
        monitor_geometry: Optional[dict] = None,
        force_ocr: bool = False,
    ) -> Optional[ScreenFrame]:
        """Captures a fresh frame on demand through the existing grim path.

        This is not a monitoring loop: it runs one capture (optionally for a
        named monitor) and updates the same authoritative frame slot used by
        the change-triggered Full Astra path. Blacklisted windows are never
        captured.
        """
        if self.privacy_guard.is_blacklisted(window_class, window_title):
            logger.info(
                "Screen capture suppressed for blacklisted window '%s'", window_class
            )
            self._latest_frame = None
            return None

        loop = asyncio.get_running_loop()
        raw_bytes = await loop.run_in_executor(
            None, lambda: self.capture_frame_ram(geometry, output=monitor)
        )
        if not raw_bytes:
            return None

        width, height = self.png_size(raw_bytes)
        text = ""
        if force_ocr:
            text = await loop.run_in_executor(None, self.perform_ocr, raw_bytes)
            text = self.privacy_guard.redact_sensitive_text(text)

        frame = ScreenFrame(
            image=raw_bytes,
            width=width,
            height=height,
            window_class=window_class,
            window_title=window_title,
            monitor=monitor,
            monitor_geometry=monitor_geometry,
            frame_hash=hashlib.sha256(raw_bytes).hexdigest(),
            extracted_text=text,
        )
        self._latest_frame = frame
        return frame

    async def process_screen_change(
        self,
        window_class: str,
        window_title: str = "",
        geometry: Optional[str] = None,
        force_ocr: bool = False,
        monitor: Optional[str] = None,
        monitor_geometry: Optional[dict] = None,
    ) -> ScreenContextRecord:
        """
        Coordinates change-triggered capture, privacy checks, OCR, and event emission.
        """
        async with self._lock:
            self._prune_expired()

            # 1. Privacy Pre-check: Never capture blacklisted windows
            if self.privacy_guard.is_blacklisted(window_class, window_title):
                logger.info("Screen capture suppressed for blacklisted window '%s'", window_class)
                self._latest_frame = None
                record = ScreenContextRecord(
                    window_class=window_class,
                    extracted_text="[PROTECTED: BLACKLISTED APPLICATION]",
                    is_sensitive=True,
                )
                self._history.append(record)
                if len(self._history) > self.max_history:
                    self._history.pop(0)

                await self.bus.publish(
                    ScreenContextUpdated(
                        window_class=window_class,
                        extracted_text="[REDACTED]",
                        ocr_confidence=1.0,
                    )
                )
                return record

            # 2. In-Memory Capture via thread executor
            loop = asyncio.get_running_loop()
            raw_bytes = await loop.run_in_executor(None, self.capture_frame_ram, geometry)
            if not raw_bytes:
                record = ScreenContextRecord(
                    window_class=window_class,
                    extracted_text="",
                    is_sensitive=False,
                )
                return record

            # 3. Change Detection via frame hash
            frame_hash = hashlib.sha256(raw_bytes).hexdigest()
            if frame_hash == self._last_frame_hash and window_class == self._last_captured_class and not force_ocr:
                logger.debug("Screen frame unchanged (hash %s); skipping redundant OCR.", frame_hash[:8])
                if self._history:
                    return self._history[-1]

            self._last_frame_hash = frame_hash
            self._last_captured_class = window_class

            # 4. Local OCR in thread executor
            raw_text = await loop.run_in_executor(None, self.perform_ocr, raw_bytes)

            # 5. Redact any discovered credentials or high-entropy tokens
            clean_text = self.privacy_guard.redact_sensitive_text(raw_text)

            width, height = self.png_size(raw_bytes)
            self._latest_frame = ScreenFrame(
                image=raw_bytes,
                width=width,
                height=height,
                window_class=window_class,
                window_title=window_title,
                monitor=monitor,
                monitor_geometry=monitor_geometry,
                frame_hash=frame_hash,
                extracted_text=clean_text,
            )
            record = ScreenContextRecord(
                window_class=window_class,
                extracted_text=clean_text,
                frame_hash=frame_hash,
                is_sensitive=False,
            )
            self._history.append(record)
            if len(self._history) > self.max_history:
                self._history.pop(0)

            # 6. Publish Event onto bus
            await self.bus.publish(
                ScreenContextUpdated(
                    window_class=window_class,
                    extracted_text=clean_text,
                    ocr_confidence=0.9 if clean_text else 0.0,
                    frame_hash=frame_hash,
                )
            )

            return record

    async def on_window_changed(self, event: WindowChanged) -> None:
        """
        Handler triggered when HyprlandListener publishes a WindowChanged event.
        """
        logger.debug("WindowChanged event received: class=%s title=%s", event.window_class, event.title)
        await self.process_screen_change(
            window_class=event.window_class,
            window_title=event.title,
        )
