"""
Comprehensive Unit Tests for Desktop Control (Phase 1) in Astra 2.0.
"""

import asyncio
from pathlib import Path
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from astra.actuators.hyprland import HyprlandActuator
from astra.actuators.system import SystemActuator
from astra.brain.reasoning import ReasoningEngine
from astra.brain.tools.schemas import get_tool_security_tier
from astra.desktop.hyprland_ipc import HyprlandIPC
from astra.desktop.manager import DesktopManager
from astra.desktop.system_control import SystemControl


class TestHyprlandIPC(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.ipc = HyprlandIPC(hyprctl_bin="/fake/hyprctl")

    async def test_get_active_window_parsing(self):
        fake_active = {
            "address": "0x55ddefa8a390",
            "class": "zen",
            "title": "Zen Browser",
            "workspace": {"id": 3, "name": "3"},
            "floating": False,
            "fullscreen": 1,
            "pinned": False,
            "pid": 7625,
        }
        with patch.object(self.ipc, "_run_hyprctl_json", new_callable=AsyncMock) as mock_json:
            mock_json.return_value = fake_active
            win = await self.ipc.get_active_window()
            self.assertIsNotNone(win)
            self.assertEqual(win["class"], "zen")
            self.assertEqual(win["workspace_id"], 3)
            self.assertTrue(win["fullscreen"])

    async def test_list_windows_filtering(self):
        fake_clients = [
            {"address": "0x1", "mapped": True, "class": "kitty", "title": "Terminal", "workspace": {"id": 1, "name": "1"}},
            {"address": "0x2", "mapped": False, "class": "hidden", "title": "Unmapped", "workspace": {"id": 1, "name": "1"}},
            {"address": "0x3", "mapped": True, "class": "code", "title": "VSCode", "workspace": {"id": 2, "name": "2"}},
        ]
        with patch.object(self.ipc, "_run_hyprctl_json", new_callable=AsyncMock) as mock_json:
            mock_json.return_value = fake_clients
            windows = await self.ipc.list_windows()
            self.assertEqual(len(windows), 2)
            self.assertEqual(windows[0]["class"], "kitty")
            self.assertEqual(windows[1]["class"], "code")

    async def test_list_workspaces_sorting(self):
        fake_workspaces = [
            {"id": 3, "name": "3", "windows": 2},
            {"id": 1, "name": "1", "windows": 1},
            {"id": 2, "name": "2", "windows": 4},
        ]
        with patch.object(self.ipc, "_run_hyprctl_json", new_callable=AsyncMock) as mock_json:
            mock_json.return_value = fake_workspaces
            workspaces = await self.ipc.list_workspaces()
            self.assertEqual(len(workspaces), 3)
            self.assertEqual(workspaces[0]["id"], 1)
            self.assertEqual(workspaces[1]["id"], 2)
            self.assertEqual(workspaces[2]["id"], 3)

    async def test_dispatch_actions(self):
        with patch.object(self.ipc, "_run_hyprctl_dispatch", new_callable=AsyncMock) as mock_disp:
            mock_disp.return_value = {"status": "success", "dispatcher": "workspace", "arg": "2"}
            res = await self.ipc.switch_workspace(2)
            self.assertEqual(res["status"], "success")
            mock_disp.assert_called_with("workspace", "2")


class TestSystemControl(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.control = SystemControl(
            wpctl_bin="/fake/wpctl",
            brightnessctl_bin="/fake/brightnessctl",
            notify_send_bin="/fake/notify-send",
        )

    async def test_get_volume_parsing(self):
        # 1. Normal unmuted output
        with patch("asyncio.create_subprocess_exec") as mock_exec:
            mock_proc = AsyncMock()
            mock_proc.communicate.return_value = (b"Volume: 0.64\n", b"")
            mock_exec.return_value = mock_proc
            vol = await self.control.get_volume()
            self.assertEqual(vol["status"], "success")
            self.assertEqual(vol["volume_percent"], 64)
            self.assertFalse(vol["is_muted"])

        # 2. Muted output
        with patch("asyncio.create_subprocess_exec") as mock_exec:
            mock_proc = AsyncMock()
            mock_proc.communicate.return_value = (b"Volume: 0.40 [MUTED]\n", b"")
            mock_exec.return_value = mock_proc
            vol = await self.control.get_volume()
            self.assertEqual(vol["status"], "success")
            self.assertEqual(vol["volume_percent"], 40)
            self.assertTrue(vol["is_muted"])

    async def test_get_brightness_parsing(self):
        with patch("asyncio.create_subprocess_exec") as mock_exec:
            mock_proc = AsyncMock()
            mock_proc.communicate.return_value = (b"amdgpu_bl1,backlight,13107,25%,65535\n", b"")
            mock_exec.return_value = mock_proc
            b = await self.control.get_brightness()
            self.assertEqual(b["status"], "success")
            self.assertEqual(b["brightness_percent"], 25)
            self.assertEqual(b["device"], "amdgpu_bl1")

    def test_get_system_stats(self):
        stats = self.control.get_system_stats()
        self.assertEqual(stats["status"], "success")
        self.assertIn("cpu_percent", stats)
        self.assertIn("memory", stats)
        self.assertIn("disk", stats)
        self.assertIn("uptime", stats)


class TestDesktopManager(unittest.IsolatedAsyncioTestCase):
    async def test_desktop_glance(self):
        mock_ipc = AsyncMock()
        mock_ipc.get_active_window.return_value = {"class": "kitty", "title": "Terminal"}
        mock_ipc.get_active_workspace.return_value = {"id": 1, "name": "1"}

        mock_sys = MagicMock()
        mock_sys.get_volume = AsyncMock(return_value={"volume_percent": 50, "is_muted": False})
        mock_sys.get_brightness = AsyncMock(return_value={"brightness_percent": 80})
        mock_sys.get_system_stats.return_value = {"cpu_percent": 12.0, "memory": {"percent": 45.0}}

        manager = DesktopManager(hyprland=mock_ipc, system=mock_sys)
        glance = await manager.get_desktop_glance()
        self.assertEqual(glance["status"], "success")
        self.assertIn("Active Window: 'Terminal'", glance["summary"])
        self.assertIn("Volume: 50%", glance["summary"])


class TestActuators(unittest.IsolatedAsyncioTestCase):
    async def test_hyprland_actuator_list_windows(self):
        mock_ipc = AsyncMock()
        mock_ipc.list_windows.return_value = [
            {"class": "zen", "title": "Zen Browser", "workspace_name": "1"}
        ]
        actuator = HyprlandActuator(ipc=mock_ipc)
        res = await actuator.execute("hyprland_control", {"action": "list_windows"})
        self.assertEqual(res["status"], "success")
        self.assertEqual(res["count"], 1)
        self.assertIn("Zen Browser", res["summary"])

    async def test_system_actuator_volume(self):
        mock_sys = AsyncMock()
        mock_sys.set_volume.return_value = {"status": "success", "volume_percent": 65}
        actuator = SystemActuator(system_control=mock_sys)
        res = await actuator.execute("linux_media_control", {"subsystem": "volume", "action": "set", "value": "65%"})
        self.assertEqual(res["status"], "success")
        self.assertEqual(res["volume_percent"], 65)

    def test_security_tiers(self):
        # Queries, focus, and volume adjustments are Tier 0
        self.assertEqual(get_tool_security_tier("hyprland_control", {"action": "list_windows"}), 0)
        self.assertEqual(get_tool_security_tier("hyprland_control", {"action": "focus"}), 0)
        self.assertEqual(get_tool_security_tier("linux_media_control", {"subsystem": "volume", "action": "set"}), 0)
        self.assertEqual(get_tool_security_tier("linux_media_control", {"subsystem": "system_stats"}), 0)


class TestDesktopReasoningIntegration(unittest.TestCase):
    def test_reasoning_tool_selection_for_desktop(self):
        mock_provider = MagicMock()
        mock_gateway = MagicMock()
        engine = ReasoningEngine(llm_provider=mock_provider, security_gateway=mock_gateway)

        test_queries = [
            ("What windows are currently open?", "hyprland_control"),
            ("Switch to workspace 2", "hyprland_control"),
            ("Set volume to 50%", "linux_media_control"),
            ("What is my current brightness?", "linux_media_control"),
            ("What is my CPU and RAM usage?", "linux_media_control"),
        ]
        for query, expected_tool in test_queries:
            tools = engine.select_tools_for_turn(query)
            self.assertIsNotNone(tools, f"No tools selected for query: '{query}'")
            tool_names = [t["function"]["name"] for t in tools]
            self.assertIn(expected_tool, tool_names, f"Expected '{expected_tool}' for query '{query}'")


if __name__ == "__main__":
    unittest.main()
