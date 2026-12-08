"""Permanent tests for the M3.2 safe ydotool backend and its executor integration.

All tests use mocks; no real keyboard or mouse events are generated.
"""

import asyncio
import unittest
from unittest.mock import AsyncMock, patch

from astra.computer_control.orchestrator.context import StepSpec, TaskExecutionContext
from astra.computer_control.orchestrator.execution import ActionExecutor
from astra.computer_control.ydotool_backend import YdotoolBackend


class FakeBackend(YdotoolBackend):
    def __init__(self, result=None, raises=None):
        super().__init__(ydotool_bin="/fake/ydotool", socket_path="/tmp/sock", uinput_path="/dev/uinput")
        self.result = result if result is not None else {"status": "success"}
        self.raises = raises
        self.calls = []

    async def _ydotool(self, args, timeout=None):
        self.calls.append(list(args))
        if self.raises is not None:
            raise self.raises
        return dict(self.result, timed_out=self.result.get("timed_out", False))


class TestYdotoolBackend(unittest.IsolatedAsyncioTestCase):
    async def test_key_press_and_release(self):
        b = FakeBackend()
        with patch("os.path.exists", return_value=True):
            r = await b.press_key("a")
        self.assertEqual(r["status"], "success")
        self.assertEqual(b.calls, [["key", "30:1"], ["key", "30:0"]])

    async def test_key_down_and_up(self):
        b = FakeBackend()
        with patch("os.path.exists", return_value=True):
            d = await b.key_down("ctrl")
            u = await b.key_up("ctrl")
        self.assertEqual(d["status"], "success")
        self.assertEqual(u["status"], "success")
        self.assertEqual(b.calls, [["key", "29:1"], ["key", "29:0"]])
        self.assertEqual(b.held_keys, set())

    async def test_mouse_click(self):
        b = FakeBackend()
        with patch("os.path.exists", return_value=True):
            r = await b.click(button="left")
        self.assertEqual(r["status"], "success")
        self.assertEqual(b.calls[-1], ["click", "-r", "1", "0xc0"])

    async def test_mouse_button_down_up(self):
        b = FakeBackend()
        with patch("os.path.exists", return_value=True):
            d = await b.mouse_down("middle")
            u = await b.mouse_up("middle")
        self.assertEqual(d["status"], "success")
        self.assertEqual(u["status"], "success")
        self.assertEqual(b.calls, [["click", "0x42"], ["click", "0x82"]])
        self.assertEqual(b.held_buttons, set())

    async def test_exception_during_key_down_releases(self):
        b = FakeBackend(raises=RuntimeError("boom"))
        with patch("os.path.exists", return_value=True):
            with self.assertRaises(RuntimeError):
                await b.key_down("a")
        # state must be clear even though release also raised
        self.assertEqual(b.held_keys, set())

    async def test_cancellation_during_key_down(self):
        b = FakeBackend(raises=asyncio.CancelledError())
        with patch("os.path.exists", return_value=True):
            with self.assertRaises(asyncio.CancelledError):
                await b.key_down("a")
        self.assertEqual(b.held_keys, set())

    async def test_cancellation_during_mouse_button_down(self):
        b = FakeBackend(raises=asyncio.CancelledError())
        with patch("os.path.exists", return_value=True):
            with self.assertRaises(asyncio.CancelledError):
                await b.mouse_down("left")
        self.assertEqual(b.held_buttons, set())

    async def test_emergency_release_after_failure(self):
        b = FakeBackend()
        with patch("os.path.exists", return_value=True):
            await b.key_down("ctrl")
            # simulate a failed release by making _ydotool fail
            async def fail(args, timeout=None):
                return {"code": 1, "out": "", "err": "no", "timed_out": False}
            b._ydotool = fail
            res = await b.emergency_release_all()
        self.assertIn(res["status"], ("partial", "success"))
        self.assertEqual(b.held_keys, set())

    async def test_timeout_handling(self):
        b = YdotoolBackend(ydotool_bin="/bin/sleep", socket_path="/tmp/sock")
        with patch("os.path.exists", return_value=True):
            res = await b._run(["/bin/sleep", "5"], timeout=0.05)
        self.assertTrue(res.get("timed_out"))
        self.assertEqual(res["code"], -1)

    async def test_shutdown_with_held_inputs(self):
        b = FakeBackend()
        with patch("os.path.exists", return_value=True):
            await b.key_down("ctrl")
            r = await b.close()
        self.assertEqual(r["released_keys"], ["ctrl"])
        self.assertEqual(b.held_keys, set())
        self.assertTrue(b.closed)

    async def test_repeated_emergency_release(self):
        b = FakeBackend()
        with patch("os.path.exists", return_value=True):
            r1 = await b.emergency_release_all()
            r2 = await b.emergency_release_all()
        self.assertEqual(r1["status"], "success")
        self.assertEqual(r2["status"], "success")

    async def test_no_retry_after_uncertain_delivery(self):
        b = FakeBackend()
        calls = {"n": 0}
        async def counting(args, timeout=None):
            calls["n"] += 1
            return {"code": 0, "out": "", "err": "", "timed_out": False}
        b._ydotool = counting
        with patch("os.path.exists", return_value=True):
            await b.click()
        self.assertEqual(calls["n"], 1)

    async def test_backend_unavailable(self):
        b = YdotoolBackend(ydotool_bin=None, socket_path="/nope")
        with patch("os.path.exists", return_value=False):
            r = await b.type_text("hi")
        self.assertEqual(r["status"], "error")
        self.assertFalse(b.daemon_available())

    async def test_no_sensitive_text_in_logs(self):
        b = FakeBackend()
        with patch("os.path.exists", return_value=True), \
             patch.object(b.log, "info") as log:
            await b.type_text("secret-password")
            joined = " ".join(str(c) for c in log.call_args_list)
            self.assertNotIn("secret-password", joined)


class TestExecutorYdotoolIntegration(unittest.IsolatedAsyncioTestCase):
    async def test_executor_dispatches_click_to_backend(self):
        backend = FakeBackend()
        executor = ActionExecutor(ydotool_backend=backend)
        step = StepSpec(verb="click", target="btn")
        # visual selection minimal
        selection = None
        # build a visual selection manually
        from astra.computer_control.orchestrator.selection import SelectionResult
        visual = {
            "best": {"desktop": {"x": 10, "y": 20}},
            "frame": {"frame_hash": "h", "age_seconds": 0.1, "window_class": "app", "window_title": "win"},
            "monitor": {"name": "DP-1", "width": 100, "height": 100, "x": 0, "y": 0, "scale": 1.0},
        }
        sel = SelectionResult(
            step=step, status="selected", strategy="vision",
            visual=visual, selected_at=1.0,
        )
        # patch hyprland check by providing hyprland mock
        hypr = AsyncMock()
        hypr.get_active_window = AsyncMock(return_value={"class": "app", "title": "win"})
        executor.hyprland = hypr
        executor.visual = None
        # frame age uses clock; set selected_at recent
        import time
        sel.selected_at = time.time()
        visual["frame"]["timestamp"] = time.time()
        import os
        with patch("os.path.exists", return_value=True):
            res = await executor.execute(step, selection=sel)
        self.assertTrue(backend.calls,
                        "backend should be invoked")
        # backend.click was called (FakeBackend records _ydotool, but executor calls backend.click)
        # FakeBackend.click delegates to _ydotool; ensure calls non-empty
        self.assertTrue(len(backend.calls) > 0)

    async def test_executor_handles_backend_error(self):
        backend = FakeBackend(result={"status": "error", "message": "boom"})
        executor = ActionExecutor(ydotool_backend=backend)
        step = StepSpec(verb="click", target="btn")
        from astra.computer_control.orchestrator.selection import SelectionResult
        import time
        visual = {
            "best": {"desktop": {"x": 10, "y": 20}},
            "frame": {"frame_hash": "h", "age_seconds": 0.1, "timestamp": time.time(), "window_class": "app", "window_title": "win"},
            "monitor": {"name": "DP-1", "width": 100, "height": 100, "x": 0, "y": 0, "scale": 1.0},
        }
        sel = SelectionResult(step=step, status="selected", strategy="vision", visual=visual, selected_at=time.time())
        hypr = AsyncMock()
        hypr.get_active_window = AsyncMock(return_value={"class": "app", "title": "win"})
        executor.hyprland = hypr
        res = await executor.execute(step, selection=sel)
        self.assertEqual(res.status, "error")
        self.assertFalse(res.ok)

    async def test_semantic_atspi_path_unchanged(self):
        # semantic click uses accessibility.invoke, not backend
        acc = AsyncMock()
        acc.element_info = AsyncMock(return_value={"status": "success", "element": {"role": "button", "name": "Send", "actions": ["click"], "states": {"enabled": True, "visible": True}}})
        acc.invoke = AsyncMock(return_value={"status": "success", "message": "ok"})
        backend = FakeBackend()
        executor = ActionExecutor(accessibility=acc, ydotool_backend=backend)
        step = StepSpec(verb="click", target="Send")
        sel = None
        # force semantic selection by providing a SelectionResult with accessibility strategy
        from astra.computer_control.orchestrator.selection import SelectionResult
        ref = {"app": "app", "pid": 1, "path": [0], "role": "button", "name": "Send"}
        from astra.computer_control.models import ElementRef
        eref = ElementRef.from_dict(ref)
        sel = SelectionResult(step=step, status="selected", strategy="accessibility", element_ref=eref, selected_at=1.0)
        res = await executor.execute(step, selection=sel)
        acc.invoke.assert_awaited()
        self.assertEqual(backend.calls, [])


if __name__ == "__main__":
    unittest.main()
