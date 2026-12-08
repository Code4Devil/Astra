"""
Hyprland Actuator for Astra 2.0.

Provides controlled Wayland window management and compositor queries through HyprlandIPC.
Enforces validation on all actions (focus, close, toggle_float, fullscreen, pin, switch_workspace,
list_windows, get_active_window, list_workspaces, move_to_workspace).
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from astra.actuators.base import BaseActuator
from astra.desktop.hyprland_ipc import HyprlandIPC

logger = logging.getLogger("astra.actuators.hyprland")


class HyprlandActuator(BaseActuator):
    """
    Actuator for Hyprland Wayland compositor window and workspace control.
    """

    name: str = "hyprland_control"

    ALLOWED_ACTIONS = {
        "focus",
        "move",
        "close",
        "toggle_float",
        "fullscreen",
        "pin",
        "switch_workspace",
        "move_to_workspace",
        "list_windows",
        "get_active_window",
        "list_workspaces",
    }

    def __init__(self, ipc: Optional[HyprlandIPC] = None) -> None:
        self.ipc = ipc or HyprlandIPC()

    async def execute(self, tool_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Dispatches window management actions via HyprlandIPC."""
        action = arguments.get("action", "").lower().strip()
        target = str(arguments.get("target", "")).strip()
        workspace = arguments.get("workspace") or target

        if action not in self.ALLOWED_ACTIONS:
            return {
                "status": "error",
                "message": f"Action '{action}' is not in allowed actions: {sorted(self.ALLOWED_ACTIONS)}",
            }

        logger.info("Executing Hyprland action '%s' with target='%s'", action, target)

        try:
            if action == "focus":
                if not target:
                    return {"status": "error", "message": "Target window name or class is required to focus."}
                return await self.ipc.focus_window(target)

            elif action == "close":
                return await self.ipc.close_window(target)

            elif action == "toggle_float":
                return await self.ipc.toggle_float(target)

            elif action == "fullscreen":
                mode = int(arguments.get("mode") or 0)
                return await self.ipc.fullscreen_window(mode)

            elif action == "pin":
                return await self.ipc.pin_window()

            elif action == "switch_workspace":
                if not workspace:
                    return {"status": "error", "message": "Workspace ID or name is required."}
                return await self.ipc.switch_workspace(workspace)

            elif action in ("move", "move_to_workspace"):
                if not workspace:
                    return {"status": "error", "message": "Destination workspace is required."}
                return await self.ipc.move_to_workspace(workspace)

            elif action == "list_windows":
                windows = await self.ipc.list_windows()
                lines = [f"Found {len(windows)} open window(s):"]
                for idx, w in enumerate(windows, 1):
                    lines.append(f"{idx}. [{w['class']}] {w['title']} (Workspace {w['workspace_name']})")
                return {
                    "status": "success",
                    "count": len(windows),
                    "windows": windows,
                    "summary": "\n".join(lines),
                }

            elif action == "get_active_window":
                win = await self.ipc.get_active_window()
                if not win:
                    return {"status": "success", "active_window": None, "summary": "No active window currently focused."}
                return {
                    "status": "success",
                    "active_window": win,
                    "summary": f"Focused window is '{win['title']}' (Class: {win['class']}, Workspace: {win['workspace_name']}).",
                }

            elif action == "list_workspaces":
                workspaces = await self.ipc.list_workspaces()
                return {
                    "status": "success",
                    "count": len(workspaces),
                    "workspaces": workspaces,
                    "summary": f"Active workspaces: {', '.join(str(w['name']) for w in workspaces)}.",
                }

            return {"status": "error", "message": f"Unhandled Hyprland action: '{action}'"}
        except Exception as e:
            logger.error("HyprlandActuator execution error: %s", e)
            return {"status": "error", "message": f"Hyprland execution failed: {e}"}
