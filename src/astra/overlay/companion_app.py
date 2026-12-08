"""
Astra Floating AI Companion — Native Desktop Overlay Software.
Built with GTK 3 & WebKit2GTK for Linux / Wayland / Hyprland.

Features:
- Borderless, transparent floating window pinned on top of all apps
- Responsive dynamic resizing for avatar, input deck, and teleprompter
- Native Wayland compositor dragging
- Automatic background server orchestration
"""

import asyncio
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.request
from typing import Optional

# Ensure GTK 3 and WebKit2 are requested before importing gi.repository
import gi
gi.require_version("Gtk", "3.0")
gi.require_version("WebKit2", "4.1")
from gi.repository import Gtk, WebKit2, Gdk, GLib

from astra.config.config import get_config
from astra.utils.logging import setup_logger

# Ensure project bin and lib are in PATH and LD_LIBRARY_PATH
project_root = Path(__file__).resolve().parent.parent.parent.parent
bin_dir = project_root / "bin"
lib_dir = bin_dir / "lib"
if bin_dir.exists():
    os.environ["PATH"] = f"{bin_dir}:{os.environ.get('PATH', '')}"
if lib_dir.exists():
    os.environ["LD_LIBRARY_PATH"] = f"{lib_dir}:{os.environ.get('LD_LIBRARY_PATH', '')}"

logger = setup_logger("astra.overlay.companion")


class AstraCompanionWindow:
    """
    Native floating desktop overlay window for Astra.
    Floats on top of all application windows across all workspaces in Hyprland.
    """

    def __init__(self, host: str = "127.0.0.1", port: int = 8765, silent: bool = False) -> None:
        self.host = host
        self.port = port
        self.silent = silent
        self.server_url = f"http://{host}:{port}/companion.html?silent={str(silent).lower()}"

        # 1. Set Wayland App ID to match Hyprland window rule
        GLib.set_prgname("astra-overlay")
        GLib.set_application_name("Astra Companion")

        # 2. Setup Top-level GTK Window with full RGBA transparency
        self.window = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
        self.window.set_title("Astra Floating Companion")
        self.window.set_wmclass("astra-overlay", "astra-overlay")
        self.window.set_role("companion-overlay")
        self.window.set_decorated(False)
        self.window.set_app_paintable(True)
        self.window.set_keep_above(True)
        self.window.stick()
        self.window.set_skip_taskbar_hint(True)
        self.window.set_skip_pager_hint(True)
        self.window.set_focus_on_map(False)

        screen = Gdk.Screen.get_default()
        rgba_visual = screen.get_rgba_visual() if screen else None
        if rgba_visual:
            self.window.set_visual(rgba_visual)

        # Set default compact size for top notch
        self.window.set_default_size(260, 42)

        # 3. Setup WebKit UserContentManager Bridge
        self.ucm = WebKit2.UserContentManager()
        self.ucm.register_script_message_handler("astra")
        self.ucm.connect("script-message-received::astra", self._on_script_message)

        # 4. Configure WebKit WebView
        self.webview = WebKit2.WebView.new_with_user_content_manager(self.ucm)
        self.webview.connect("permission-request", lambda wv, req: req.allow())
        transparent_color = Gdk.RGBA()
        transparent_color.parse("rgba(0,0,0,0)")
        self.webview.set_background_color(transparent_color)

        settings = self.webview.get_settings()
        settings.set_enable_write_console_messages_to_stdout(True)
        settings.set_enable_developer_extras(False)
        settings.set_enable_smooth_scrolling(True)
        settings.set_hardware_acceleration_policy(WebKit2.HardwareAccelerationPolicy.ALWAYS)

        # 5. Connect Drag & Destruction Signals
        self.window.connect("destroy", self._on_destroy)
        self.window.connect("delete-event", lambda *_: False)

        # Mouse press on window for dragging fallback
        self.last_click_time = 0
        self.manually_dragged = False
        self.window.add(self.webview)

    def load_ui(self) -> None:
        """Loads the companion interface from the local Astra server."""
        logger.info(f"Loading companion overlay from {self.server_url}")
        self.webview.load_uri(self.server_url)

    def show(self) -> None:
        """Shows the floating companion window."""
        self.window.show_all()

    def _monitor_geometry(self):
        """Returns (width, height) of the focused monitor in logical pixels, or None."""
        try:
            out = subprocess.run(["hyprctl", "-j", "monitors"], capture_output=True, timeout=1.0)
            monitors = json.loads(out.stdout.decode("utf-8"))
            if not monitors:
                return None
            mon = next((m for m in monitors if m.get("focused")), monitors[0])
            scale = mon.get("scale") or 1
            width = int(mon.get("width", 1920) / scale)
            height = int(mon.get("height", 1080) / scale)
            return width, height
        except Exception:
            return None

    def _recenter_overlay(self, w: int, h: int = 0) -> None:
        """Pins the overlay flush to the top edge, horizontally centered, and clamped inside the screen.

        The overlay is meant to hang from the very top of the screen (like a notch). Every resize
        therefore re-asserts ``y = 0`` and clamps both axes so the window can never drift off-screen.
        """
        if self.manually_dragged:
            return
        try:
            lua_cmd = f"""
local wins = hl.get_windows()
local mon = hl.get_active_monitor()
if not mon then return end
local scale = mon.scale or 1
local MW = mon.width / scale
local MH = mon.height / scale
for _, win in ipairs(wins) do
    if win.class == 'astra-overlay' then
        if win.at and win.at.y > 15 then return end
        local cw = ({w} and {w} > 50) and {w} or ((win.size and win.size.x > 50) and win.size.x or 320)
        local ch = ({h} and {h} > 50) and {h} or ((win.size and win.size.y > 50) and win.size.y or 60)
        if cw > MW then cw = MW end
        if ch > MH - 8 then ch = MH - 8 end
        local target_x = math.floor((MW - cw) / 2)
        if target_x < 0 then target_x = 0 end
        hl.dispatch(hl.dsp.window.move({{ x = target_x, y = 0, relative = false, window = win }}))
        return
    end
end
"""
            subprocess.Popen(
                ["hyprctl", "repl", lua_cmd],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL
            )
        except Exception:
            pass

    def _reassert_geometry(self, w: int, h: int) -> bool:
        """Re-pins the overlay shortly after a resize so the compositor cannot leave it adrift."""
        self._recenter_overlay(w, h)
        return False  # one-shot GLib timeout

    def _on_script_message(self, user_content_manager, javascript_result) -> None:
        """Handles messages sent from JavaScript in the companion UI."""
        try:
            val = javascript_result.get_js_value().to_json(0)
            data = json.loads(val)
            action = data.get("action")

            if action == "resize":
                w = int(data.get("width") or data.get("w", 320))
                h = int(data.get("height") or data.get("h", 84))

                # Clamp the requested size to the monitor so it can never spill off-screen.
                geom = self._monitor_geometry()
                if geom:
                    mw, mh = geom
                    w = max(200, min(w, mw))
                    h = max(42, min(h, mh - 8))

                # Reset previous requisitions and update size request so Wayland compositor shrinks immediately
                self.window.set_size_request(-1, -1)
                self.webview.set_size_request(w, h)
                self.window.resize(w, h)
                self.window.queue_resize()
                self._recenter_overlay(w, h)
                # Re-assert the geometry once the compositor has settled, so the notch top stays flush.
                GLib.timeout_add(120, self._reassert_geometry, w, h)
                GLib.timeout_add(340, self._reassert_geometry, w, h)

            elif action == "drag":
                self.manually_dragged = True
                # Trigger native Wayland / Hyprland compositor window dragging
                dev_mgr = Gdk.Display.get_default().get_device_manager()
                pointer = dev_mgr.get_client_pointer()
                _, x_root, y_root = pointer.get_position()
                time_now = Gtk.get_current_event_time()
                self.window.begin_move_drag(1, int(x_root), int(y_root), time_now)

            elif action == "close":
                logger.info("Close requested from companion UI.")
                Gtk.main_quit()

            elif action == "minimize":
                self.window.iconify()

            elif action == "workspace_mode":
                only_s = bool(data.get("only_s", False))
                self._set_only_s_mode(only_s)

            elif action == "copy":
                text = str(data.get("text", ""))
                if text:
                    try:
                        subprocess.run(["wl-copy", text], check=False)
                    except Exception:
                        pass

        except Exception as e:
            logger.debug(f"Script message handling error: {e}")

    def _set_only_s_mode(self, enabled: bool) -> None:
        """Shifts Astra between all workspaces (pinned) and Caelestia special workspace (Win + S)."""
        try:
            if enabled:
                lua_cmd = """
local wins = hl.get_windows()
for _, win in ipairs(wins) do
    if win.class == 'astra-overlay' then
        if win.pinned then
            hl.dispatch(hl.dsp.window.pin({ window = win }))
        end
        hl.dispatch(hl.dsp.window.move({ workspace = 'special:special', window = win }))
        break
    end
end
"""
            else:
                lua_cmd = """
local wins = hl.get_windows()
local active_ws = hl.get_active_workspace()
local target_ws = (active_ws and active_ws.id) and tostring(active_ws.id) or '1'
for _, win in ipairs(wins) do
    if win.class == 'astra-overlay' then
        hl.dispatch(hl.dsp.window.move({ workspace = target_ws, window = win }))
        if not win.pinned then
            hl.dispatch(hl.dsp.window.pin({ window = win }))
        end
        break
    end
end
"""
            subprocess.Popen(
                ["hyprctl", "repl", lua_cmd],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL
            )
        except Exception:
            pass

    def _on_destroy(self, *args) -> None:
        Gtk.main_quit()


def ensure_backend_running(host: str = "127.0.0.1", port: int = 8765) -> None:
    """Verifies that the Astra 2.0 backend daemon is alive; starts it in background if needed."""
    url = f"http://{host}:{port}/"
    req = urllib.request.Request(url, headers={"User-Agent": "Astra-Companion-Launcher"})
    try:
        with urllib.request.urlopen(req, timeout=1.0) as resp:
            if resp.status == 200:
                logger.info("Astra 2.0 backend daemon is already running.")
                return
    except Exception:
        pass

    logger.info("Astra 2.0 daemon not running; initiating start...")
    # 1. Try systemctl --user start astra-daemon
    try:
        res = subprocess.run(["systemctl", "--user", "start", "astra-daemon"], capture_output=True, timeout=3.0)
        if res.returncode == 0:
            for _ in range(25):
                time.sleep(0.2)
                try:
                    with urllib.request.urlopen(req, timeout=0.5) as r:
                        if r.status == 200:
                            logger.info("Astra 2.0 daemon started via systemd.")
                            return
                except Exception:
                    continue
    except Exception:
        pass

    # 2. Fallback: Launch astra.daemon subprocess directly
    venv_py = sys.executable
    cmd = [venv_py, "-m", "astra.daemon", "--host", host, "--port", str(port)]
    env = dict(os.environ)
    env["PYTHONPATH"] = str(project_root / "src")
    subprocess.Popen(cmd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)

    # Wait for server to bind
    for _ in range(35):
        time.sleep(0.2)
        try:
            with urllib.request.urlopen(req, timeout=0.5) as resp:
                if resp.status == 200:
                    logger.info("Astra 2.0 backend server is now listening.")
                    return
        except Exception:
            continue


def ensure_ollama_running() -> None:
    """Verifies that local Ollama LLM is alive; starts it in background with AMD iGPU enabled if needed."""
    url = "http://127.0.0.1:11434/api/version"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Astra-Launcher"})
        with urllib.request.urlopen(req, timeout=0.8) as resp:
            if resp.status == 200:
                logger.info("Local Ollama service is already running.")
                return
    except Exception:
        pass

    candidates = [
        str(bin_dir / "ollama"),
        shutil.which("ollama"),
        "/home/kartikgrover/.local/bin/ollama"
    ]
    ollama_bin = next((c for c in candidates if c and Path(c).exists()), None)
    if ollama_bin:
        logger.info(f"Starting local Ollama service via {ollama_bin} with AMD iGPU enabled...")
        env = dict(os.environ)
        env["OLLAMA_IGPU_ENABLE"] = "1"
        try:
            subprocess.Popen([ollama_bin, "serve"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            for _ in range(35):
                time.sleep(0.2)
                try:
                    req = urllib.request.Request(url, headers={"User-Agent": "Astra-Launcher"})
                    with urllib.request.urlopen(req, timeout=0.5) as resp:
                        if resp.status == 200:
                            logger.info("Local Ollama service is now active.")
                            return
                except Exception:
                    continue
        except Exception as e:
            logger.warning(f"Failed to auto-start Ollama: {e}")


def run_companion(host: str = "127.0.0.1", port: int = 8765, silent: bool = False) -> None:
    """Entrypoint to launch the Astra Floating Desktop Companion."""
    if "--silent" in sys.argv or "-s" in sys.argv:
        silent = True

    ensure_ollama_running()
    ensure_backend_running(host=host, port=port)

    # Initialize GTK
    Gtk.init(sys.argv)

    companion = AstraCompanionWindow(host=host, port=port, silent=silent)
    companion.load_ui()
    companion.show()

    # Catch Ctrl+C
    def _sigint_handler(*_):
        Gtk.main_quit()

    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, Gtk.main_quit)
    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, Gtk.main_quit)

    print("==========================================================")
    print("      Astra Floating Desktop Companion Active             ")
    print("==========================================================")
    print("Status: Floating on top of all windows across every app")
    print("Drag: Click & drag anywhere on the avatar to reposition")
    print("Press Ctrl+C or click the [x] button to close.")

    Gtk.main()


if __name__ == "__main__":
    run_companion()
