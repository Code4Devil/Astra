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

        # Set default compact size matching reference image 2
        self.window.set_default_size(320, 84)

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
        settings.set_enable_write_console_messages_to_stdout(False)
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

    def _recenter_overlay(self, w: int) -> None:
        """Keeps the floating companion overlay horizontally centered at top of screen."""
        try:
            lua_cmd = f"""
local wins = hl.get_windows()
local mon = hl.get_active_monitor()
for _, win in ipairs(wins) do
    if win.class == 'astra-overlay' then
        local mw = mon.width / (mon.scale or 1)
        local cur_w = (win.size and win.size.x > 50) and win.size.x or {w}
        local target_x = math.floor((mw - cur_w) / 2)
        if not win.at or math.abs(win.at.x - target_x) > 1 then
            hl.dispatch(hl.dsp.window.move({{ x = target_x, y = 24, relative = false, window = win }}))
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

    def _on_script_message(self, user_content_manager, javascript_result) -> None:
        """Handles messages sent from JavaScript in the companion UI."""
        try:
            val = javascript_result.get_js_value().to_json(0)
            data = json.loads(val)
            action = data.get("action")

            if action == "resize":
                w = int(data.get("width") or data.get("w", 320))
                h = int(data.get("height") or data.get("h", 84))
                # Reset previous requisitions and update size request so Wayland compositor shrinks immediately
                self.window.set_size_request(-1, -1)
                self.webview.set_size_request(w, h)
                self.window.resize(w, h)
                self.window.queue_resize()
                self._recenter_overlay(w)

            elif action == "drag":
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
    """Verifies that the Astra backend server is alive; starts it in background if needed."""
    url = f"http://{host}:{port}/api/status"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Astra-Companion-Launcher"})
        with urllib.request.urlopen(req, timeout=1.0) as resp:
            if resp.status == 200:
                logger.info("Astra backend server is already running.")
                return
    except Exception:
        pass

    logger.info("Starting Astra backend server in background daemon thread...")
    from astra.communication.server import AsyncGUIServer

    def _run_server_thread():
        async def _async_main():
            server = AsyncGUIServer(host=host, port=port)
            await server.start()
            while True:
                await asyncio.sleep(3600)

        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        loop.run_until_complete(_async_main())

    t = threading.Thread(target=_run_server_thread, daemon=True)
    t.start()

    # Wait for server to bind
    for _ in range(30):
        time.sleep(0.1)
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Astra-Launcher"})
            with urllib.request.urlopen(req, timeout=0.5) as resp:
                if resp.status == 200:
                    logger.info("Astra backend server is now listening.")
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
