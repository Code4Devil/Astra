"""
Linux System and Media Actuator for Astra 2.0.

Manages desktop audio volume (wpctl/PipeWire), display brightness (brightnessctl),
hardware & battery telemetry (psutil), media playback, and desktop notifications.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
import subprocess
from typing import Any, Dict, Optional

from astra.actuators.base import BaseActuator
from astra.desktop.mpris import MPRISClient
from astra.desktop.system_control import SystemControl

logger = logging.getLogger("astra.actuators.system")


class SystemActuator(BaseActuator):
    """
    Actuator for controlling Linux system settings, volume, brightness, telemetry, and MPRIS media.
    """

    name: str = "linux_media_control"

    def __init__(
        self,
        system_control: Optional[SystemControl] = None,
        mpris: Optional[MPRISClient] = None,
    ) -> None:
        self.control = system_control or SystemControl()
        self.mpris = mpris or MPRISClient()

    async def execute(self, tool_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Dispatches to the specified Linux subsystem."""
        subsystem = str(arguments.get("subsystem") or "").lower().strip()
        action = str(arguments.get("action") or "").lower().strip()
        value = arguments.get("value")
        player = str(arguments.get("player") or arguments.get("target") or "").strip() or None

        # Auto-infer subsystem if omitted
        if not subsystem:
            if action in ("play", "pause", "toggle", "next", "prev", "stop", "play_pause", "list_players", "now_playing"):
                subsystem = "media"
            elif action in ("mute", "unmute", "set_volume", "get_volume"):
                subsystem = "volume"
            elif action in ("set_brightness", "get_brightness"):
                subsystem = "brightness"

        logger.info(
            "Executing System action: subsystem='%s', action='%s', value='%s', player='%s'",
            subsystem, action, value, player
        )

        try:
            if subsystem == "volume":
                return await self._handle_volume(action, value)
            elif subsystem == "brightness":
                return await self._handle_brightness(action, value)
            elif subsystem in ("system_stats", "telemetry", "hardware", "specs", "cpu", "ram"):
                return self.control.get_system_stats()
            elif subsystem == "notification":
                msg = str(value or "Notification from Astra").strip()
                title = arguments.get("title") or "Astra Assistant"
                return await self.control.send_notification(title=title, message=msg)
            elif subsystem in ("media", "music", "playback", "player"):
                return await self._handle_media(action, value, player=player)
            else:
                return {
                    "status": "error",
                    "message": f"Unsupported subsystem: '{subsystem}'. Expected volume, brightness, system_stats, notification, or media.",
                }
        except Exception as e:
            logger.error("SystemActuator error: %s", e)
            return {"status": "error", "message": f"System execution failed: {e}"}

    async def _handle_volume(self, action: str, value: Optional[Any]) -> Dict[str, Any]:
        """Handles volume query and adjustments via SystemControl."""
        if action in ("get", "status", "query", "check") or (not action and value is None):
            return await self.control.get_volume()

        elif action in ("mute", "unmute", "toggle_mute"):
            mute_state = "toggle" if action == "toggle_mute" else (action == "mute")
            return await self.control.set_mute(mute_state)

        elif action == "raise":
            delta = int(str(value or "5").rstrip("%"))
            return await self.control.adjust_volume(delta)

        elif action == "lower":
            delta = int(str(value or "5").rstrip("%"))
            return await self.control.adjust_volume(-delta)

        elif action in ("set", ""):
            # Parse target percentage
            val_str = str(value or "50").rstrip("%").strip()
            try:
                pct = int(float(val_str))
            except ValueError:
                pct = 50
            return await self.control.set_volume(pct)

        return {"status": "error", "message": f"Unknown volume action '{action}'"}

    async def _handle_brightness(self, action: str, value: Optional[Any]) -> Dict[str, Any]:
        """Handles display brightness query and adjustments."""
        if action in ("get", "status", "query", "check") or (not action and value is None):
            return await self.control.get_brightness()

        elif action == "raise":
            delta = int(str(value or "10").rstrip("%"))
            return await self.control.adjust_brightness(delta)

        elif action == "lower":
            delta = int(str(value or "10").rstrip("%"))
            return await self.control.adjust_brightness(-delta)

        elif action in ("set", ""):
            val_str = str(value or "50").rstrip("%").strip()
            try:
                pct = int(float(val_str))
            except ValueError:
                pct = 50
            return await self.control.set_brightness(pct)

        return {"status": "error", "message": f"Unknown brightness action '{action}'"}

    async def _handle_media(
        self,
        action: str,
        value: Optional[Any],
        player: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Handles MPRIS v2 media playback, track queries, and controls."""
        clean_action = action.lower().strip()

        # 1. Play / Resume
        if clean_action in ("play", "resume"):
            # If value points to a local media file and mpv is available, launch mpv
            if value and shutil.which("mpv") and os.path.exists(str(value)):
                try:
                    subprocess.Popen(
                        ["mpv", "--no-video", "--really-quiet", str(value)],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                    return {
                        "status": "success",
                        "subsystem": "media",
                        "action": "play",
                        "message": f"Playing '{value}' using mpv media player.",
                    }
                except Exception as e:
                    logger.warning("Failed launching mpv: %s", e)
            return await self.mpris.play(target=player)

        # 2. Pause
        elif clean_action == "pause":
            return await self.mpris.pause(target=player)

        # 3. Toggle Play/Pause
        elif clean_action in ("toggle", "play_pause", "playpause"):
            return await self.mpris.play_pause(target=player)

        # 4. Stop
        elif clean_action == "stop":
            return await self.mpris.stop(target=player)

        # 5. Next Track
        elif clean_action in ("next", "next_track", "skip"):
            return await self.mpris.next(target=player)

        # 6. Previous Track
        elif clean_action in ("prev", "previous", "previous_track", "back"):
            return await self.mpris.previous(target=player)

        # 7. Query Current Track / Playback Status
        elif clean_action in ("status", "query", "get", "get_current_track", "metadata", "now_playing", "current") or (not clean_action and not value):
            return await self.mpris.get_current_track(target=player)

        # 8. List Open Media Players
        elif clean_action in ("list", "list_players", "discover", "players"):
            players = await self.mpris.list_players()
            summary = (
                f"Found {len(players)} active media player(s): " + ", ".join(p["identity"] for p in players)
                if players
                else "No active media players currently running."
            )
            return {
                "status": "success",
                "action": "list_players",
                "count": len(players),
                "players": players,
                "summary": summary,
            }

        # 9. Set Media Player Volume
        elif clean_action in ("volume", "set_volume") and value is not None:
            val_str = str(value).rstrip("%").strip()
            try:
                pct = int(float(val_str))
            except ValueError:
                pct = 50
            return await self.mpris.set_player_volume(pct, target=player)

        # Fallback to simulated/playerctl if unknown action
        return {
            "status": "error",
            "subsystem": "media",
            "message": f"Unknown media action '{action}'. Supported: play, pause, toggle, stop, next, previous, status, list_players, volume.",
        }
