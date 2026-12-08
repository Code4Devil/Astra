"""
Unified Desktop Manager for Astra 2.0.

Coordinates:
- Hyprland Wayland compositor window & workspace operations
- PipeWire volume & brightness adjustments
- Hardware telemetry & battery monitoring
- Desktop application launching
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from astra.actuators.app_launcher import AppLauncherActuator
from astra.desktop.hyprland_ipc import HyprlandIPC
from astra.desktop.mpris import MPRISClient
from astra.desktop.system_control import SystemControl

logger = logging.getLogger("astra.desktop.manager")


class DesktopManager:
    """
    Central coordinator for Linux desktop control on CachyOS / Hyprland.
    """

    def __init__(
        self,
        hyprland: Optional[HyprlandIPC] = None,
        system: Optional[SystemControl] = None,
        app_launcher: Optional[AppLauncherActuator] = None,
        mpris: Optional[MPRISClient] = None,
    ) -> None:
        self.hyprland = hyprland or HyprlandIPC()
        self.system = system or SystemControl()
        self.launcher = app_launcher or AppLauncherActuator()
        self.mpris = mpris or MPRISClient()

    async def get_desktop_glance(self) -> Dict[str, Any]:
        """Provides a consolidated snapshot of active desktop state."""
        active_win = await self.hyprland.get_active_window()
        active_ws = await self.hyprland.get_active_workspace()
        vol = await self.system.get_volume()
        bright = await self.system.get_brightness()
        stats = self.system.get_system_stats()
        media = await self.mpris.get_current_track()

        win_str = f"'{active_win.get('title', active_win.get('class'))}'" if active_win else "None"
        ws_str = str(active_ws.get("name", active_ws.get("id", 1))) if active_ws else "1"

        summary_parts = [
            f"Workspace {ws_str}",
            f"Active Window: {win_str}",
            f"Volume: {vol.get('volume_percent')}%{' [MUTED]' if vol.get('is_muted') else ''}",
            f"Brightness: {bright.get('brightness_percent')}%",
            f"CPU: {stats.get('cpu_percent')}%",
            f"RAM: {stats.get('memory', {}).get('percent')}%",
        ]
        if media and media.get("playback_status") == "Playing" and media.get("title"):
            summary_parts.append(f"Media: Playing '{media.get('title')}' ({media.get('player')})")

        return {
            "status": "success",
            "active_window": active_win,
            "active_workspace": active_ws,
            "volume": vol,
            "brightness": bright,
            "system_stats": stats,
            "media": media,
            "summary": " | ".join(summary_parts),
        }

    async def launch_application(self, app_name: str, arguments: Optional[str] = None) -> Dict[str, Any]:
        """Launches a desktop application by name or common alias."""
        return await self.launcher.launch(app_name, flags=arguments)

    async def manage_window(
        self,
        action: str,
        target: Optional[str] = None,
        workspace: Optional[str | int] = None,
    ) -> Dict[str, Any]:
        """Executes a validated Hyprland window/workspace action."""
        clean_action = action.lower().strip()

        if clean_action == "focus":
            if not target:
                return {"status": "error", "message": "Target window name, class, or address is required to focus."}
            return await self.hyprland.focus_window(target)

        elif clean_action == "close":
            return await self.hyprland.close_window(target or "")

        elif clean_action == "toggle_float":
            return await self.hyprland.toggle_float(target or "")

        elif clean_action == "fullscreen":
            return await self.hyprland.fullscreen_window()

        elif clean_action == "pin":
            return await self.hyprland.pin_window()

        elif clean_action in ("switch_workspace", "change_workspace"):
            ws = workspace or target
            if ws is None:
                return {"status": "error", "message": "Workspace number or name is required."}
            return await self.hyprland.switch_workspace(ws)

        elif clean_action == "move_to_workspace":
            ws = workspace or target
            if ws is None:
                return {"status": "error", "message": "Destination workspace is required."}
            return await self.hyprland.move_to_workspace(ws)

        elif clean_action == "list_windows":
            windows = await self.hyprland.list_windows()
            lines = [f"Found {len(windows)} open window(s):"]
            for idx, w in enumerate(windows, 1):
                lines.append(f"{idx}. [{w['class']}] {w['title']} (Workspace {w['workspace_name']})")
            return {
                "status": "success",
                "count": len(windows),
                "windows": windows,
                "summary": "\n".join(lines),
            }

        elif clean_action == "get_active_window":
            win = await self.hyprland.get_active_window()
            if not win:
                return {"status": "success", "active_window": None, "summary": "No active window currently focused."}
            return {
                "status": "success",
                "active_window": win,
                "summary": f"Focused window is '{win['title']}' (Class: {win['class']}, Workspace: {win['workspace_name']}).",
            }

        elif clean_action == "list_workspaces":
            workspaces = await self.hyprland.list_workspaces()
            return {
                "status": "success",
                "count": len(workspaces),
                "workspaces": workspaces,
                "summary": f"Active workspaces: {', '.join(str(w['name']) for w in workspaces)}.",
            }

        return {"status": "error", "message": f"Unsupported window action: '{action}'"}
