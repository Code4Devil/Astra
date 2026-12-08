"""
Hyprland IPC State Listener for Astra 2.0.

Connects to Hyprland's asynchronous UNIX socket2 (.socket2.sock),
monitors active window and workspace transitions, enforces privacy blacklists,
and publishes strongly-typed WindowChanged events onto the AsyncEventBus.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import subprocess
from pathlib import Path
from typing import Optional

from astra.events.bus import AsyncEventBus
from astra.events.events import WindowChanged
from astra.perception.privacy import PrivacyGuard

logger = logging.getLogger(__name__)


class HyprlandListener:
    """
    Asynchronous listener for Hyprland compositor events.
    Streams events from socket2, extracts window metadata, and notifies the event bus.
    """

    def __init__(
        self,
        event_bus: AsyncEventBus,
        privacy_guard: Optional[PrivacyGuard] = None,
        socket_path: Optional[str] = None,
    ) -> None:
        self.bus = event_bus
        self.privacy_guard = privacy_guard or PrivacyGuard()
        self._custom_socket_path = socket_path
        self._running = False
        self._task: Optional[asyncio.Task] = None
        self._current_window_class = ""
        self._current_window_title = ""
        self._current_workspace = 1

    @property
    def is_running(self) -> bool:
        return self._running

    def resolve_socket_path(self) -> Optional[Path]:
        """
        Resolves the path to Hyprland's socket2 (.socket2.sock).
        Checks custom socket override, then HYPRLAND_INSTANCE_SIGNATURE in XDG_RUNTIME_DIR.
        """
        if self._custom_socket_path:
            return Path(self._custom_socket_path)

        signature = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")
        runtime_dir = os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")

        if signature:
            sock = Path(runtime_dir) / "hypr" / signature / ".socket2.sock"
            if sock.exists():
                return sock

        # Scan for any available Hyprland socket in runtime dir
        hypr_base = Path(runtime_dir) / "hypr"
        if hypr_base.is_dir():
            for entry in hypr_base.iterdir():
                cand = entry / ".socket2.sock"
                if cand.exists():
                    return cand

        return None

    def query_active_window(self) -> dict:
        """
        Synchronously queries hyprctl for the currently focused window details.
        Returns a dict with class, title, address, and workspace if available.
        """
        if not shutil.which("hyprctl"):
            return {}

        try:
            res = subprocess.run(
                ["hyprctl", "activewindow", "-j"],
                capture_output=True,
                text=True,
                timeout=2.0,
                check=False,
            )
            if res.returncode == 0 and res.stdout.strip():
                return json.loads(res.stdout)
        except Exception as e:
            logger.debug("Failed to query active window via hyprctl: %s", e)

        return {}

    def parse_event_line(self, line: str) -> Optional[WindowChanged]:
        """
        Parses a single raw Hyprland socket2 line (event>>data).
        Returns a WindowChanged event if the event pertains to active window state, else None.
        """
        line = line.strip()
        if ">>" not in line:
            return None

        event_name, data = line.split(">>", 1)

        if event_name == "activewindow":
            # Format: activewindow>>class,title
            parts = data.split(",", 1)
            win_class = parts[0]
            win_title = parts[1] if len(parts) > 1 else ""

            self._current_window_class = win_class
            self._current_window_title = win_title

            is_sensitive = self.privacy_guard.is_blacklisted(win_class, win_title)
            safe_title = "[REDACTED: PRIVATE WINDOW]" if is_sensitive else win_title

            return WindowChanged(
                window_class=win_class,
                title=safe_title,
                workspace_id=self._current_workspace,
            )

        elif event_name == "activewindowv2":
            # Format: activewindowv2>>windowaddress (hex)
            # Query hyprctl to resolve class and title
            addr = data.strip()
            win_info = self.query_active_window()
            win_class = win_info.get("class", self._current_window_class or "unknown")
            win_title = win_info.get("title", self._current_window_title or "")
            pid = win_info.get("pid")

            self._current_window_class = win_class
            self._current_window_title = win_title

            is_sensitive = self.privacy_guard.is_blacklisted(win_class, win_title)
            safe_title = "[REDACTED: PRIVATE WINDOW]" if is_sensitive else win_title

            return WindowChanged(
                window_class=win_class,
                title=safe_title,
                workspace_id=self._current_workspace,
                address=addr,
                pid=pid,
            )

        elif event_name == "workspace":
            # Format: workspace>>workspace_name
            try:
                self._current_workspace = int(data)
            except ValueError:
                self._current_workspace = data

            is_sensitive = self.privacy_guard.is_blacklisted(self._current_window_class, self._current_window_title)
            safe_title = "[REDACTED: PRIVATE WINDOW]" if is_sensitive else self._current_window_title

            return WindowChanged(
                window_class=self._current_window_class,
                title=safe_title,
                workspace_id=self._current_workspace,
            )

        return None

    async def _listen_loop(self) -> None:
        """Background loop reading from Hyprland socket2 with exponential reconnect backoff."""
        backoff = 1.0
        while self._running:
            sock_path = self.resolve_socket_path()
            if not sock_path or not sock_path.exists():
                logger.debug("Hyprland socket2 not available; retrying in %.1fs...", backoff)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2.0, 30.0)
                continue

            try:
                reader, writer = await asyncio.open_unix_connection(str(sock_path))
                backoff = 1.0
                logger.info("Connected to Hyprland socket2 at %s", sock_path)

                while self._running:
                    line_bytes = await reader.readline()
                    if not line_bytes:
                        logger.warning("Hyprland socket2 closed connection; reconnecting...")
                        break

                    line = line_bytes.decode("utf-8", errors="replace").strip()
                    if not line:
                        continue

                    event = self.parse_event_line(line)
                    if event:
                        await self.bus.publish(event)

                writer.close()
                await writer.wait_closed()

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.warning("Hyprland listener error: %s; reconnecting in %.1fs", e, backoff)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2.0, 30.0)

    async def start(self) -> None:
        """Starts the background Hyprland socket listener."""
        if self._running:
            return
        self._running = True
        self._task = asyncio.create_task(self._listen_loop())
        logger.info("Hyprland state listener started.")

    async def stop(self) -> None:
        """Stops the background listener gracefully."""
        self._running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        logger.info("Hyprland state listener stopped.")
