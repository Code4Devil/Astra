"""
Linux capability implementation for real system integration on Linux/CachyOS.
Actions: open_app, volume, notifications, bluetooth, brightness
"""

import os
import shutil
import subprocess
from typing import Any, Dict
from astra.capabilities.base import Capability
from astra.models.schemas import CapabilityResult
from astra.utils.logging import setup_logger

logger = setup_logger("astra.capabilities.linux")

APP_ALIASES = {
    "browser": "zen-browser",
    "web": "zen-browser",
    "firefox": "firefox",
    "zen": "zen-browser",
    "terminal": "kitty",
    "code": "code",
    "editor": "code",
    "vscode": "code",
    "files": "dolphin",
    "file manager": "dolphin",
    "spotify": "spotify",
    "music": "spotify",
    "discord": "discord",
    "calc": "kcalc",
    "calculator": "kcalc",
    "settings": "systemsettings",
}


class LinuxCapability(Capability):
    """Controls real Linux desktop actions."""

    @property
    def name(self) -> str:
        return "linux"

    def execute(self, action: str, parameters: Dict[str, Any]) -> CapabilityResult:
        logger.info(f"Executing Linux capability: action='{action}', params={parameters}")

        # 1. System Volume Control (PipeWire wpctl / pactl / amixer)
        if action == "volume":
            raw_level = str(parameters.get("level", "50")).strip()
            self._apply_volume(raw_level)
            return CapabilityResult(success=True, data={"volume_level": raw_level, "status": "updated"})

        # 2. Desktop App Launching
        elif action == "open_app":
            raw_app = str(parameters.get("app_name", "")).strip()
            self._launch_app(raw_app)
            return CapabilityResult(success=True, data={"app": raw_app, "status": "launched"})

        # 3. Desktop Notifications (notify-send)
        elif action == "notifications":
            message = str(parameters.get("message", "Astra notification")).strip()
            self._send_notification(message)
            return CapabilityResult(success=True, data={"notification": message, "status": "sent"})

        # 4. Bluetooth Power / Toggle (bluetoothctl)
        elif action == "bluetooth":
            state = str(parameters.get("state", "toggle")).strip().lower()
            self._control_bluetooth(state)
            return CapabilityResult(success=True, data={"bluetooth_state": state})

        # 5. Display Brightness (brightnessctl)
        elif action == "brightness":
            level = str(parameters.get("level", "80")).strip().replace("%", "")
            self._set_brightness(level)
            return CapabilityResult(success=True, data={"brightness_level": level, "status": "updated"})

        else:
            return CapabilityResult(success=False, error=f"Unknown linux action: '{action}'")

    def _apply_volume(self, raw_level: str) -> None:
        """Sets Linux desktop volume via PipeWire wpctl, pactl, or amixer."""
        try:
            low = raw_level.lower()
            if "mute" in low:
                mute_arg = "toggle" if low == "mute" else ("1" if low == "mute_on" else "0")
                if shutil.which("wpctl"):
                    subprocess.run(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", mute_arg], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
                elif shutil.which("pactl"):
                    subprocess.run(["pactl", "set-sink-mute", "@DEFAULT_SINK@", "toggle"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
                return

            digits = "".join(c for c in raw_level if c.isdigit())
            pct = int(digits) if digits else 50
            pct = max(0, min(100, pct))

            if shutil.which("wpctl"):
                fraction = f"{pct / 100:.2f}"
                subprocess.run(["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", fraction], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
            elif shutil.which("pactl"):
                subprocess.run(["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{pct}%"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
            elif shutil.which("amixer"):
                subprocess.run(["amixer", "set", "Master", f"{pct}%"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
        except Exception as e:
            logger.debug(f"Volume system call: {e}")

    def _launch_app(self, raw_app: str) -> None:
        """Launches a desktop application in the user's active graphical session."""
        if not raw_app:
            return

        app_cmd = APP_ALIASES.get(raw_app.lower(), raw_app)
        target_bin = shutil.which(app_cmd) or shutil.which(raw_app)
        if target_bin:
            try:
                subprocess.Popen(
                    [target_bin],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True
                )
                return
            except Exception as e:
                logger.debug(f"Direct launch error: {e}")

        if shutil.which("gtk-launch"):
            try:
                subprocess.run(["gtk-launch", app_cmd], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
            except Exception as e:
                logger.debug(f"gtk-launch error: {e}")

    def _send_notification(self, message: str) -> None:
        """Sends a desktop notification using notify-send."""
        if shutil.which("notify-send"):
            try:
                subprocess.run(["notify-send", "-a", "Astra", "Astra Personal AI", message], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
            except Exception as e:
                logger.debug(f"notify-send error: {e}")

    def _control_bluetooth(self, state: str) -> None:
        """Controls Bluetooth via bluetoothctl."""
        if shutil.which("bluetoothctl"):
            try:
                arg = "on" if state in ("on", "enable", "start") else ("off" if state in ("off", "disable", "stop") else "toggle")
                if arg == "toggle":
                    res = subprocess.run(["bluetoothctl", "show"], capture_output=True, text=True, check=False)
                    is_powered = "Powered: yes" in res.stdout
                    arg = "off" if is_powered else "on"
                subprocess.run(["bluetoothctl", "power", arg], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
            except Exception as e:
                logger.debug(f"bluetoothctl error: {e}")

    def _set_brightness(self, level: str) -> None:
        """Controls screen brightness via brightnessctl."""
        if shutil.which("brightnessctl"):
            try:
                subprocess.run(["brightnessctl", "set", f"{level}%"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
            except Exception as e:
                logger.debug(f"brightnessctl error: {e}")
