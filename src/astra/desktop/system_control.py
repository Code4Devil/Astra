"""
Linux System Controls and Diagnostics for Astra 2.0.

Provides non-blocking async operations for:
- PipeWire audio volume and mute management via `wpctl`
- Display backlight brightness via `brightnessctl`
- Hardware & system telemetry (CPU, RAM, Disk, Battery, Uptime) via `psutil`
- Desktop notifications via `notify-send`
"""

from __future__ import annotations

import asyncio
import logging
import re
import shutil
import time
from typing import Any, Dict, Optional
import psutil

logger = logging.getLogger("astra.desktop.system")


class SystemControl:
    """
    Non-blocking system interface for audio, display, and hardware diagnostics.
    """

    def __init__(
        self,
        wpctl_bin: Optional[str] = None,
        brightnessctl_bin: Optional[str] = None,
        notify_send_bin: Optional[str] = None,
    ) -> None:
        self.wpctl_bin = wpctl_bin or shutil.which("wpctl")
        self.brightnessctl_bin = brightnessctl_bin or shutil.which("brightnessctl")
        self.notify_send_bin = notify_send_bin or shutil.which("notify-send")

    # --------------------------------------------------------------------------
    # Audio Volume & Mute (wpctl)
    # --------------------------------------------------------------------------

    async def get_volume(self) -> Dict[str, Any]:
        """Returns current volume percentage and mute status from PipeWire default sink."""
        if not self.wpctl_bin:
            return {"status": "simulated", "volume_percent": 50, "is_muted": False}

        cmd = [self.wpctl_bin, "get-volume", "@DEFAULT_AUDIO_SINK@"]
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=2.0)
            text = stdout.decode("utf-8", errors="ignore").strip()
            # Example outputs: "Volume: 0.65" or "Volume: 0.65 [MUTED]"
            match = re.search(r"Volume:\s+([0-9]*\.?[0-9]+)", text)
            if match:
                raw_vol = float(match.group(1))
                percent = int(round(raw_vol * 100))
                is_muted = "[MUTED]" in text
                return {
                    "status": "success",
                    "volume_percent": percent,
                    "is_muted": is_muted,
                    "raw_output": text,
                }
            return {"status": "error", "message": f"Could not parse volume output: '{text}'"}
        except Exception as e:
            logger.debug("Failed getting volume via wpctl: %s", e)
            return {"status": "error", "message": str(e)}

    async def set_volume(self, percent: int) -> Dict[str, Any]:
        """Sets default audio sink volume to a specified percentage (0 to 150)."""
        if not self.wpctl_bin:
            return {"status": "simulated", "volume_percent": percent}

        val = max(0, min(150, percent)) / 100.0
        cmd = [self.wpctl_bin, "set-volume", "@DEFAULT_AUDIO_SINK@", f"{val:.2f}"]
        try:
            proc = await asyncio.create_subprocess_exec(*cmd)
            await asyncio.wait_for(proc.communicate(), timeout=2.0)
            return {
                "status": "success",
                "volume_percent": percent,
                "summary": f"Volume set to {percent}%.",
            }
        except Exception as e:
            return {"status": "error", "message": f"Failed setting volume: {e}"}

    async def adjust_volume(self, delta_percent: int) -> Dict[str, Any]:
        """Adjusts volume up or down by delta percentage points (e.g. +5 or -5)."""
        if not self.wpctl_bin:
            return {"status": "simulated", "delta": delta_percent}

        sign = "+" if delta_percent >= 0 else "-"
        mag = abs(delta_percent)
        cmd = [self.wpctl_bin, "set-volume", "@DEFAULT_AUDIO_SINK@", f"{mag}%{sign}"]
        try:
            proc = await asyncio.create_subprocess_exec(*cmd)
            await asyncio.wait_for(proc.communicate(), timeout=2.0)
            new_vol = await self.get_volume()
            return {
                "status": "success",
                "volume_percent": new_vol.get("volume_percent"),
                "summary": f"Volume adjusted to {new_vol.get('volume_percent')}%.",
            }
        except Exception as e:
            return {"status": "error", "message": f"Failed adjusting volume: {e}"}

    async def set_mute(self, state: bool | str = "toggle") -> Dict[str, Any]:
        """Sets mute state (True: muted, False: unmuted, 'toggle': toggle)."""
        if not self.wpctl_bin:
            return {"status": "simulated", "state": state}

        arg = "toggle" if state == "toggle" else ("1" if state else "0")
        cmd = [self.wpctl_bin, "set-mute", "@DEFAULT_AUDIO_SINK@", arg]
        try:
            proc = await asyncio.create_subprocess_exec(*cmd)
            await asyncio.wait_for(proc.communicate(), timeout=2.0)
            vol_info = await self.get_volume()
            action_desc = "muted" if vol_info.get("is_muted") else "unmuted"
            return {
                "status": "success",
                "is_muted": vol_info.get("is_muted", False),
                "summary": f"Audio is now {action_desc}.",
            }
        except Exception as e:
            return {"status": "error", "message": f"Failed setting mute state: {e}"}

    # --------------------------------------------------------------------------
    # Backlight Brightness (brightnessctl)
    # --------------------------------------------------------------------------

    async def get_brightness(self) -> Dict[str, Any]:
        """Returns current display brightness percentage via brightnessctl."""
        if not self.brightnessctl_bin:
            return {"status": "simulated", "brightness_percent": 70}

        cmd = [self.brightnessctl_bin, "-m"]
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=2.0)
            text = stdout.decode("utf-8", errors="ignore").strip()
            # Example: "amdgpu_bl1,backlight,13107,20%,65535"
            parts = text.split(",")
            if len(parts) >= 4:
                pct_str = parts[3].rstrip("%")
                return {
                    "status": "success",
                    "device": parts[0],
                    "brightness_percent": int(pct_str),
                }
            return {"status": "error", "message": f"Unexpected brightness output: '{text}'"}
        except Exception as e:
            logger.debug("Failed getting brightness: %s", e)
            return {"status": "error", "message": str(e)}

    async def set_brightness(self, percent: int) -> Dict[str, Any]:
        """Sets display brightness to specified percentage (1 to 100)."""
        if not self.brightnessctl_bin:
            return {"status": "simulated", "brightness_percent": percent}

        val = max(1, min(100, percent))
        cmd = [self.brightnessctl_bin, "set", f"{val}%"]
        try:
            proc = await asyncio.create_subprocess_exec(*cmd)
            await asyncio.wait_for(proc.communicate(), timeout=2.0)
            return {
                "status": "success",
                "brightness_percent": val,
                "summary": f"Brightness set to {val}%.",
            }
        except Exception as e:
            return {"status": "error", "message": f"Failed setting brightness: {e}"}

    async def adjust_brightness(self, delta_percent: int) -> Dict[str, Any]:
        """Adjusts display brightness up or down by delta percentage points."""
        if not self.brightnessctl_bin:
            return {"status": "simulated", "delta": delta_percent}

        sign = "+" if delta_percent >= 0 else "-"
        mag = abs(delta_percent)
        cmd = [self.brightnessctl_bin, "set", f"{mag}%{sign}"]
        try:
            proc = await asyncio.create_subprocess_exec(*cmd)
            await asyncio.wait_for(proc.communicate(), timeout=2.0)
            info = await self.get_brightness()
            return {
                "status": "success",
                "brightness_percent": info.get("brightness_percent"),
                "summary": f"Brightness adjusted to {info.get('brightness_percent')}%.",
            }
        except Exception as e:
            return {"status": "error", "message": f"Failed adjusting brightness: {e}"}

    # --------------------------------------------------------------------------
    # Hardware & System Telemetry (psutil)
    # --------------------------------------------------------------------------

    def get_system_stats(self) -> Dict[str, Any]:
        """Returns comprehensive real-time system performance metrics."""
        cpu = psutil.cpu_percent(interval=None)
        mem = psutil.virtual_memory()
        disk = psutil.disk_usage("/")
        battery = psutil.sensors_battery()

        # Uptime calculation
        uptime_sec = max(0.0, time.time() - psutil.boot_time())
        hours = int(uptime_sec // 3600)
        minutes = int((uptime_sec % 3600) // 60)
        uptime_str = f"{hours}h {minutes}m" if hours > 0 else f"{minutes}m"

        return {
            "status": "success",
            "cpu_percent": round(cpu, 1),
            "memory": {
                "percent": round(mem.percent, 1),
                "used_gb": round(mem.used / (1024**3), 2),
                "total_gb": round(mem.total / (1024**3), 2),
            },
            "disk": {
                "percent": round(disk.percent, 1),
                "free_gb": round(disk.free / (1024**3), 2),
                "total_gb": round(disk.total / (1024**3), 2),
            },
            "battery": {
                "percent": round(battery.percent, 1) if battery else None,
                "is_charging": bool(battery.power_plugged) if battery else False,
            } if battery else None,
            "uptime_seconds": int(uptime_sec),
            "uptime": uptime_str,
            "summary": (
                f"CPU: {cpu}% | RAM: {mem.percent}% ({round(mem.used / (1024**3), 1)}/{round(mem.total / (1024**3), 1)} GB) | "
                f"Disk: {round(disk.free / (1024**3), 1)} GB free | "
                f"Battery: {round(battery.percent, 0) if battery else 'N/A'}%"
                + (" ⚡" if battery and battery.power_plugged else "")
            ),
        }

    # --------------------------------------------------------------------------
    # Desktop Notifications (notify-send)
    # --------------------------------------------------------------------------

    async def send_notification(
        self,
        title: str,
        message: str,
        urgency: str = "normal",
        icon: str = "dialog-information",
    ) -> Dict[str, Any]:
        """Dispatches an interactive Linux desktop notification."""
        if not self.notify_send_bin:
            return {"status": "simulated", "title": title, "message": message}

        cmd = [
            self.notify_send_bin,
            "-a", "Astra",
            "-i", icon,
            "-u", urgency,
            title,
            message,
        ]
        try:
            proc = await asyncio.create_subprocess_exec(*cmd)
            await asyncio.wait_for(proc.communicate(), timeout=3.0)
            return {"status": "success", "title": title, "message": message}
        except Exception as e:
            return {"status": "error", "message": f"Failed sending notification: {e}"}
