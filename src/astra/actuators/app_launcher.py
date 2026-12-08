"""
Desktop Application Launcher Actuator for Astra 2.0.

Provides robust, instant launching of desktop applications, GUI utilities,
and system tools across Wayland/Hyprland and Linux desktop environments.
"""

from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path
import shlex
import shutil
import subprocess
from typing import Any, Dict, List, Optional

from astra.actuators.base import BaseActuator

logger = logging.getLogger(__name__)

# Known binary aliases and candidate launch commands
COMMON_APP_MAP: Dict[str, List[str]] = {
    "antigravity": ["/var/lib/snapd/snap/bin/antigravity", "antigravity"],
    "spotify": ["/usr/bin/spotify", "spotify"],
    "zen": ["zen-browser", "zen"],
    "zen-browser": ["zen-browser", "zen"],
    "browser": ["zen-browser", "zen", "google-chrome-stable", "google-chrome", "firefox", "chromium"],
    "chrome": ["google-chrome-stable", "google-chrome", "chromium"],
    "firefox": ["firefox"],
    "code": ["code", "codium"],
    "vscode": ["code", "codium"],
    "editor": ["code", "codium", "gedit", "kate", "nvim"],
    "terminal": ["kitty", "foot", "alacritty", "gnome-terminal", "wezterm", "xterm"],
    "kitty": ["kitty"],
    "discord": ["discord", "vesktop", "webcord"],
    "telegram": ["telegram-desktop"],
    "files": ["nautilus", "thunar", "dolphin", "pcmanfm"],
    "file manager": ["nautilus", "thunar", "dolphin", "pcmanfm"],
    "nautilus": ["nautilus"],
    "thunar": ["thunar"],
    "calculator": ["gnome-calculator", "kcalc", "qalculate-gtk"],
    "calc": ["gnome-calculator", "kcalc", "qalculate-gtk"],
    "settings": ["gnome-control-center", "systemsettings"],
    "obs": ["obs"],
    "vlc": ["vlc"],
    "slack": ["slack"],
    "steam": ["steam"],
}

EXTRA_SEARCH_DIRS: List[Path] = [
    Path("/var/lib/snapd/snap/bin"),
    Path("/var/lib/flatpak/exports/bin"),
    Path.home() / ".local" / "bin",
    Path("/usr/local/bin"),
    Path("/usr/bin"),
]


class AppLauncherActuator(BaseActuator):
    """
    Launches desktop applications with intelligent binary discovery,
    desktop entry resolution, and headless Wayland session attachment.
    """

    name: str = "app_launch"

    def _resolve_binary(self, app_name: str) -> Optional[str]:
        """Resolves an application name to an executable path on disk."""
        clean = app_name.strip().lower()

        # 1. Check known aliases
        candidates = COMMON_APP_MAP.get(clean, [clean])

        for cand in candidates:
            # Direct executable check
            if Path(cand).is_file() and os.access(cand, os.X_OK):
                return str(cand)

            # Search in PATH
            found = shutil.which(cand)
            if found:
                return found

            # Search in extra system paths
            for extra in EXTRA_SEARCH_DIRS:
                p = extra / cand
                if p.is_file() and os.access(p, os.X_OK):
                    return str(p)

        # 2. Check for partial name match in extra dirs
        for extra in EXTRA_SEARCH_DIRS:
            if extra.is_dir():
                for item in extra.iterdir():
                    if item.is_file() and clean in item.name.lower() and os.access(item, os.X_OK):
                        return str(item)

        return None

    def _launch_desktop_file(self, app_name: str) -> bool:
        """Attempts to launch an application via gtk-launch using desktop entries."""
        if not shutil.which("gtk-launch"):
            return False

        clean = app_name.strip().lower()
        search_dirs = [
            Path("/usr/share/applications"),
            Path("/var/lib/snapd/desktop/applications"),
            Path("/var/lib/flatpak/exports/share/applications"),
            Path.home() / ".local" / "share" / "applications",
        ]

        # Look for matching .desktop file
        desktop_id = None
        for d in search_dirs:
            if not d.is_dir():
                continue
            for f in d.glob("*.desktop"):
                fname = f.stem.lower()
                if fname == clean or fname.startswith(f"{clean}_") or fname.endswith(f"_{clean}"):
                    desktop_id = f.name
                    break
            if desktop_id:
                break

        if desktop_id:
            try:
                subprocess.Popen(
                    ["gtk-launch", desktop_id],
                    start_new_session=True,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                logger.info("Launched app via desktop entry '%s'", desktop_id)
                return True
            except Exception as e:
                logger.warning("gtk-launch failed for '%s': %s", desktop_id, e)

        return False

    async def execute(self, tool_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Launches the requested application."""
        app_name = (arguments.get("app_name") or "").strip()
        args_str = arguments.get("args")

        if not app_name:
            return {"status": "error", "message": "App name cannot be empty."}

        # 1. Resolve binary executable
        resolved_bin = self._resolve_binary(app_name)

        if resolved_bin:
            cmd = [resolved_bin]
            if args_str:
                cmd.extend(shlex.split(str(args_str)))

            try:
                # Inherit environment with Wayland and Display variables intact
                env = dict(os.environ)
                proc = subprocess.Popen(
                    cmd,
                    start_new_session=True,
                    env=env,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                logger.info("Successfully launched '%s' with PID %d (cmd: %s)", app_name, proc.pid, cmd)
                return {
                    "status": "success",
                    "app_name": app_name,
                    "binary": resolved_bin,
                    "pid": proc.pid,
                    "message": f"Successfully launched {app_name}.",
                }
            except Exception as e:
                logger.error("Failed to spawn process for '%s': %s", app_name, e)
                return {"status": "error", "message": f"Failed to spawn application {app_name}: {e}"}

        # 2. Fallback to desktop file launch
        if self._launch_desktop_file(app_name):
            return {
                "status": "success",
                "app_name": app_name,
                "message": f"Successfully launched {app_name} via desktop application entry.",
            }

        # 3. Fallback to xdg-open if URL or document
        if app_name.startswith(("http://", "https://", "file://", "mailto:")) or shutil.which(app_name):
            try:
                subprocess.Popen(
                    ["xdg-open", app_name],
                    start_new_session=True,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                return {
                    "status": "success",
                    "app_name": app_name,
                    "message": f"Opened {app_name} via default system handler.",
                }
            except Exception as e:
                logger.warning("xdg-open fallback failed: %s", e)

        return {
            "status": "error",
            "message": f"Could not find an installed application or executable matching '{app_name}'.",
        }
