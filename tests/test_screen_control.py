"""Phase 1 tests for Wayland keyboard/mouse control (single input controller)."""

import json
import unittest
from unittest.mock import AsyncMock, patch

from astra.actuators.screen_control import ScreenControlActuator


class FakeActuator(ScreenControlActuator):
    """Actuator with scripted backend output; no real input is generated."""

    def __init__(self, run_results=None, ydotool_result=None):
        super().__init__(
            hyprctl_bin="/fake/hyprctl",
            ydotool_bin="/fake/ydotool",
            wtype_bin="/fake/wtype",
        )
        self.run_calls = []
        self.ydotool_calls = []
        self.run_results = list(run_results or [])
        self.ydotool_result = ydotool_result or {"code": 0, "out": "", "err": ""}

    async def _run(self, cmd, timeout=5.0):
        self.run_calls.append(cmd)
        if self.run_results:
            result = self.run_results.pop(0)
            if isinstance(result, Exception):
                raise result
            return result
        return {"code": 0, "out": "", "err": ""}

    async def _ydotool(self, args, timeout=5.0):
        self.ydotool_calls.append(args)
        return self.ydotool_result


class TestCursorControl(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.actuator = FakeActuator()

    def test_is_hyprland_false_without_signature(self):
        with patch.dict("os.environ", {}, clear=True):
            self.assertFalse(self.actuator.is_hyprland)

    async def test_move_cursor_wraps_lua_dispatch_and_verifies(self):
        self.actuator.run_results = [
            {"code": 0, "out": "table: 0x1", "err": ""},          # hl.dispatch
            {"code": 0, "out": json.dumps({"x": 300, "y": 350}), "err": ""},  # -j cursorpos
        ]
        with patch.dict("os.environ", {"HYPRLAND_INSTANCE_SIGNATURE": "sig"}, clear=True):
            result = await self.actuator.move_cursor(300, 350)

        self.assertEqual(result["status"], "success")
        self.assertEqual(result["backend"], "hyprland")
        command = " ".join(self.actuator.run_calls[0])
        self.assertIn("hl.dispatch(hl.dsp.cursor.move", command)
        self.assertIn("x=300", command)

    async def test_move_cursor_falls_back_when_cursor_did_not_move(self):
        self.actuator.run_results = [
            {"code": 0, "out": "table: 0x1", "err": ""},
            {"code": 0, "out": json.dumps({"x": 10, "y": 10}), "err": ""},
            {"code": 0, "out": "", "err": ""},  # ydotool move
        ]
        with patch.dict("os.environ", {"HYPRLAND_INSTANCE_SIGNATURE": "sig"}, clear=True):
            result = await self.actuator.move_cursor(300, 350)

        self.assertEqual(result["status"], "success")
        self.assertEqual(result["backend"], "ydotool")
        self.assertEqual(self.actuator.ydotool_calls[-1], ["mousemove", "--absolute", "300", "350"])

    async def test_move_cursor_lua_error_is_not_a_success(self):
        self.actuator.run_results = [
            {"code": 0, "out": "error: bad syntax", "err": ""},
        ]
        self.actuator.ydotool_result = {"code": -1, "out": "", "err": "daemon down"}
        with patch.dict("os.environ", {}, clear=True):
            result = await self.actuator.move_cursor(5, 6)
        self.assertEqual(result["status"], "error")


class TestButtons(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.actuator = FakeActuator()

    async def test_click_at_position_moves_then_clicks(self):
        with patch.object(self.actuator, "move_cursor", new=AsyncMock(return_value={"status": "success"})) as move:
            result = await self.actuator.click(x=120, y=240, button="left")
        move.assert_awaited_once_with(120, 240)
        self.assertEqual(result["status"], "success")
        self.assertEqual(self.actuator.ydotool_calls[-1], ["click", "-r", "1", "0xc0"])

    async def test_double_right_click(self):
        result = await self.actuator.click(button="right", double=True)
        self.assertEqual(result["status"], "success")
        self.assertEqual(self.actuator.ydotool_calls[-1], ["click", "-r", "2", "0xc1"])

    async def test_mouse_down_then_up(self):
        down = await self.actuator.mouse_down("middle")
        up = await self.actuator.mouse_up("middle")
        self.assertEqual(down["status"], "success")
        self.assertEqual(up["status"], "success")
        self.assertEqual(self.actuator.ydotool_calls[0], ["click", "0x42"])
        self.assertEqual(self.actuator.ydotool_calls[1], ["click", "0x82"])

    async def test_unknown_button_rejected(self):
        result = await self.actuator.click(button="pinky")
        self.assertEqual(result["status"], "error")
        self.assertEqual(self.actuator.ydotool_calls, [])

    async def test_drag_interpolates_and_releases(self):
        with patch.object(self.actuator, "move_cursor", new=AsyncMock(return_value={"status": "success"})) as move:
            result = await self.actuator.drag(0, 0, 100, 100, steps=4)
        self.assertEqual(result["status"], "success")
        # initial move + one move per interpolation step
        self.assertEqual(move.await_count, 5)
        self.assertEqual(self.actuator.ydotool_calls[0], ["click", "0x40"])
        self.assertEqual(self.actuator.ydotool_calls[-1], ["click", "0x80"])

    async def test_drag_releases_even_when_movement_fails(self):
        failing = AsyncMock(side_effect=[
            {"status": "success"},
            {"status": "error", "message": "boom"},
        ])
        with patch.object(self.actuator, "move_cursor", new=failing):
            result = await self.actuator.drag(0, 0, 50, 0, steps=8)
        self.assertEqual(result["status"], "error")
        self.assertEqual(self.actuator.ydotool_calls, [["click", "0x40"], ["click", "0x80"]])

    async def test_scroll_falls_back_to_keyboard(self):
        self.actuator.ydotool_result = {"code": -1, "out": "", "err": "no daemon"}
        with patch.object(
            self.actuator, "send_keys", new=AsyncMock(return_value={"status": "success"})
        ) as keys:
            result = await self.actuator.scroll("down", 2)
        keys.assert_awaited_once_with("Next", repeat=2)
        self.assertEqual(result["backend"], "keyboard")


class TestKeyboard(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.actuator = FakeActuator()

    async def test_key_down_and_up_use_evdev_codes(self):
        down = await self.actuator.key_down("ctrl")
        up = await self.actuator.key_up("ctrl")
        self.assertEqual(down["status"], "success")
        self.assertEqual(up["status"], "success")
        self.assertEqual(self.actuator.ydotool_calls[0], ["key", "29:1"])
        self.assertEqual(self.actuator.ydotool_calls[1], ["key", "29:0"])

    async def test_unknown_key_rejected(self):
        result = await self.actuator.key_down("banana")
        self.assertEqual(result["status"], "error")
        self.assertEqual(self.actuator.ydotool_calls, [])

    async def test_send_keys_builds_wtype_modifiers(self):
        result = await self.actuator.send_keys("ctrl+shift+t")
        self.assertEqual(result["status"], "success")
        self.assertEqual(
            self.actuator.run_calls[-1],
            ["/fake/wtype", "-M", "ctrl", "-M", "shift", "-k", "t", "-m", "shift", "-m", "ctrl"],
        )

    async def test_type_text_chunks_long_input(self):
        text = "a" * 2500
        result = await self.actuator.type_text(text)
        self.assertEqual(result["status"], "success")
        typed = [call[-1] for call in self.actuator.run_calls]
        self.assertEqual([len(chunk) for chunk in typed], [1000, 1000, 500])
        self.assertEqual("".join(typed), text)

    async def test_type_text_empty_rejected(self):
        result = await self.actuator.type_text("")
        self.assertEqual(result["status"], "error")


class TestCapabilities(unittest.IsolatedAsyncioTestCase):
    async def test_capabilities_report_missing_daemon(self):
        actuator = FakeActuator()
        with patch.dict("os.environ", {"XDG_RUNTIME_DIR": "/run/user/1000"}, clear=True), \
                patch("os.path.exists", return_value=False):
            caps = actuator.capabilities()
        self.assertFalse(caps["ydotool_daemon"])
        self.assertIsNone(caps["buttons"])
        self.assertEqual(caps["keyboard_text"], "wtype")
        self.assertTrue(caps["hint"])

    async def test_capabilities_action_is_exposed(self):
        actuator = FakeActuator()
        with patch("os.path.exists", return_value=True):
            result = await actuator.execute("screen_control", {"action": "capabilities"})
        self.assertEqual(result["status"], "success")
        self.assertTrue(result["ydotool_daemon"])
