"""
Hyprland IPC Client for Astra 2.0 Desktop Control.

Provides safe, non-blocking asynchronous interaction with the Hyprland Wayland compositor:
- Querying active window, workspace, and client lists via `hyprctl -j`
- Dispatching strictly allowlisted window management actions (focus, close, move, toggle_float, fullscreen, pin, workspace)
- Native Wayland compatibility without X11 dependencies.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import subprocess
from typing import Any, Dict, List, Optional

logger = logging.getLogger("astra.desktop.hyprland")

ALLOWED_DISPATCH_ACTIONS = {
    "focus",
    "close",
    "toggle_float",
    "fullscreen",
    "pin",
    "switch_workspace",
    "move_to_workspace",
}


class HyprlandIPC:
    """
    Non-blocking async client for Hyprland compositor querying and window management.
    """

    def __init__(self, hyprctl_bin: Optional[str] = None) -> None:
        self.hyprctl_bin = hyprctl_bin or shutil.which("hyprctl")

    @property
    def is_available(self) -> bool:
        """Returns True if running under Hyprland, hyprctl binary is available, and socket is present."""
        if not self.hyprctl_bin or not os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
            return False
        sig = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")
        uid = os.getuid()
        xdg_runtime = os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{uid}")
        sock_path = os.path.join(xdg_runtime, "hypr", sig, ".socket.sock")
        return os.path.exists(sock_path)

    async def _run_hyprctl(self, cmd: List[str]) -> Optional[subprocess.CompletedProcess]:
        """Runs a hyprctl command in the default executor so the event loop never blocks."""
        loop = asyncio.get_running_loop()

        def _run() -> subprocess.CompletedProcess:
            return subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=3.0,
                check=False,
            )

        try:
            return await loop.run_in_executor(None, _run)
        except subprocess.TimeoutExpired:
            logger.warning("hyprctl command timed out: %s", cmd)
        except Exception as e:
            logger.debug("Error running hyprctl %s: %s", cmd, e)
        return None

    async def _run_hyprctl_json(self, args: List[str]) -> Any:
        """Runs a hyprctl command with -j and parses JSON output."""
        if not self.is_available:
            return None

        proc = await self._run_hyprctl([self.hyprctl_bin, "-j"] + args)
        if proc is None:
            return None
        if proc.returncode == 0 and proc.stdout:
            try:
                return json.loads(proc.stdout)
            except json.JSONDecodeError:
                logger.debug("hyprctl %s returned invalid JSON: %s", args, proc.stdout[:200])
                return None
        logger.debug("hyprctl %s failed: %s", args, (proc.stderr or "").strip())
        return None

    async def _run_hyprctl_dispatch(self, dispatcher: str, arg: str = "") -> Dict[str, Any]:
        """Dispatches an action via `hyprctl dispatch <dispatcher> <arg>`."""
        if not self.is_available:
            return {
                "status": "simulated",
                "dispatcher": dispatcher,
                "arg": arg,
                "message": "Hyprland socket not accessible; simulated command.",
            }

        cmd = [self.hyprctl_bin, "dispatch", dispatcher]
        if arg:
            cmd.append(arg)

        proc = await self._run_hyprctl(cmd)
        if proc is None:
            return {
                "status": "error",
                "dispatcher": dispatcher,
                "arg": arg,
                "message": "hyprctl did not complete (binary missing or timed out)",
            }

        out_str = (proc.stdout or "").strip()
        err_str = (proc.stderr or "").strip()

        if proc.returncode == 0:
            return {
                "status": "success",
                "dispatcher": dispatcher,
                "arg": arg,
                "output": out_str or "ok",
            }
        if "Couldn't connect" in (err_str or out_str) or "HYPRLAND_INSTANCE_SIGNATURE" in (err_str or out_str):
            return {
                "status": "simulated",
                "dispatcher": dispatcher,
                "arg": arg,
                "message": f"Hyprland socket unreachable: {err_str or out_str}; simulated command.",
            }
        return {
            "status": "error",
            "dispatcher": dispatcher,
            "arg": arg,
            "message": err_str or out_str or f"Process exited with {proc.returncode}",
        }

    # --------------------------------------------------------------------------
    # Queries
    # --------------------------------------------------------------------------

    async def get_active_window(self) -> Optional[Dict[str, Any]]:
        """Returns details about the currently focused desktop window."""
        raw = await self._run_hyprctl_json(["activewindow"])
        if not raw or not isinstance(raw, dict) or not raw.get("address"):
            return None
        return {
            "address": raw.get("address"),
            "class": raw.get("class", ""),
            "title": raw.get("title", ""),
            "workspace_id": raw.get("workspace", {}).get("id"),
            "workspace_name": raw.get("workspace", {}).get("name"),
            "floating": raw.get("floating", False),
            "fullscreen": bool(raw.get("fullscreen", 0)),
            "pinned": raw.get("pinned", False),
            "pid": raw.get("pid"),
            "monitor_id": raw.get("monitor"),
        }

    async def list_windows(self) -> List[Dict[str, Any]]:
        """Returns all open, mapped client windows across workspaces."""
        raw = await self._run_hyprctl_json(["clients"])
        if not raw or not isinstance(raw, list):
            return []

        windows = []
        for w in raw:
            if not isinstance(w, dict) or not w.get("mapped"):
                continue
            windows.append({
                "address": w.get("address"),
                "class": w.get("class", ""),
                "title": w.get("title", ""),
                "workspace_id": w.get("workspace", {}).get("id"),
                "workspace_name": w.get("workspace", {}).get("name"),
                "floating": w.get("floating", False),
                "fullscreen": bool(w.get("fullscreen", 0)),
                "pinned": w.get("pinned", False),
                "pid": w.get("pid"),
                "monitor_id": w.get("monitor"),
            })
        return windows

    async def list_workspaces(self) -> List[Dict[str, Any]]:
        """Returns all active workspaces and their window counts."""
        raw = await self._run_hyprctl_json(["workspaces"])
        if not raw or not isinstance(raw, list):
            return []

        workspaces = []
        for ws in raw:
            if not isinstance(ws, dict):
                continue
            workspaces.append({
                "id": ws.get("id"),
                "name": ws.get("name"),
                "monitor": ws.get("monitor"),
                "windows_count": ws.get("windows", 0),
                "has_fullscreen": ws.get("hasfullscreen", False),
                "last_window_title": ws.get("lastwindowtitle", ""),
            })
        return sorted(workspaces, key=lambda x: x.get("id", 0))

    async def get_active_workspace(self) -> Optional[Dict[str, Any]]:
        """Returns details about the currently active workspace."""
        raw = await self._run_hyprctl_json(["activeworkspace"])
        if not raw or not isinstance(raw, dict):
            return None
        return {
            "id": raw.get("id"),
            "name": raw.get("name"),
            "monitor": raw.get("monitor"),
            "windows_count": raw.get("windows", 0),
        }

    async def get_monitors(self) -> List[Dict[str, Any]]:
        """Returns the monitor layout (resolution, scale, offset, transform).

        Coordinates and offsets are Hyprland's logical layout values; width and
        height are the physical mode dimensions. Consumers must divide by
        ``scale`` before using logical coordinates for input.
        """
        raw = await self._run_hyprctl_json(["monitors"])
        if not raw or not isinstance(raw, list):
            return []
        monitors = []
        for m in raw:
            if not isinstance(m, dict):
                continue
            monitors.append({
                "id": m.get("id"),
                "name": m.get("name", ""),
                "width": m.get("width", 0),
                "height": m.get("height", 0),
                "scale": m.get("scale", 1.0) or 1.0,
                "x": m.get("x", 0),
                "y": m.get("y", 0),
                "transform": m.get("transform", 0),
                "focused": bool(m.get("focused", False)),
                "description": m.get("description", ""),
                "active_workspace": (m.get("activeWorkspace") or {}).get("name"),
            })
        return monitors

    # --------------------------------------------------------------------------
    # Dispatched Actions
    # --------------------------------------------------------------------------

    async def focus_window(self, target: str) -> Dict[str, Any]:
        """Focuses a window by class name, window title, or hex address."""
        selector = target.strip()
        if not selector.startswith(("address:", "class:", "title:", "pid:")):
            selector = f"address:{selector}" if selector.startswith("0x") else f"class:{selector}"
        return await self._run_hyprctl_dispatch("focuswindow", selector)

    async def close_window(self, target: str = "") -> Dict[str, Any]:
        """Closes a target window, or the currently focused window if omitted."""
        if target:
            selector = target.strip()
            if not selector.startswith(("address:", "class:", "title:", "pid:")):
                selector = f"address:{selector}" if selector.startswith("0x") else f"class:{selector}"
            return await self._run_hyprctl_dispatch("closewindow", selector)
        return await self._run_hyprctl_dispatch("killactive")

    async def toggle_float(self, target: str = "") -> Dict[str, Any]:
        """Toggles tiling/floating state for a window."""
        return await self._run_hyprctl_dispatch("togglefloating", target)

    async def fullscreen_window(self, mode: int = 0) -> Dict[str, Any]:
        """Toggles fullscreen mode (0: standard fullscreen, 1: maximize)."""
        return await self._run_hyprctl_dispatch("fullscreen", str(mode))

    async def pin_window(self) -> Dict[str, Any]:
        """Pins/unpins active window across all workspaces."""
        return await self._run_hyprctl_dispatch("pin")

    async def switch_workspace(self, workspace_id_or_name: str | int) -> Dict[str, Any]:
        """Switches current monitor to specified workspace ID or name."""
        return await self._run_hyprctl_dispatch("workspace", str(workspace_id_or_name))

    async def move_to_workspace(self, workspace_id_or_name: str | int) -> Dict[str, Any]:
        """Moves active window to specified workspace."""
        return await self._run_hyprctl_dispatch("movetoworkspace", str(workspace_id_or_name))
