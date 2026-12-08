"""M3.1 validation/hardening tests.

These tests cover the M3.1 audit surface that M3 did not exercise:

* synchronous AT-SPI diagnostics (``available`` / ``status``) reporting
  availability correctly and never raising;
* guard lifecycle thread/concurrency safety (concurrent ``aclose``, new calls
  while draining, cancellation during shutdown, reopen after close);
* guard ownership: a stack refuses to adopt an already-closed guard, and a
  closed guard reports ``closed``;
* event-monitor stop is bounded and never raises;
* synchronous diagnostics are documented as excluded from the guard.
"""

import asyncio
import threading
import time
import unittest
from unittest.mock import patch

from astra.computer_control.accessibility import (
    AccessibilityController,
    AccessibilityUnavailable,
    ElementRef,
)
from astra.computer_control.orchestrator import AtspiGuard, ComputerControlStack


async def wait_until(predicate, timeout=3.0, interval=0.01):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        await asyncio.sleep(interval)
    return bool(predicate())


class FakeStateSet:
    def __init__(self, states):
        self.states = {state.replace("_", "-").lower() for state in states}

    def contains(self, state_type):
        nick = getattr(state_type, "value_nick", str(state_type)).lower()
        return nick in self.states


class FakeNode:
    def __init__(self, name, role, children=None, states=None, pid=4242):
        self.name = name
        self.role = role
        self.children = list(children or [])
        self.states = FakeStateSet(states or ["ENABLED", "VISIBLE", "SHOWING", "SENSITIVE"])
        self.pid = pid

    def get_name(self):
        return self.name

    def get_description(self):
        return ""

    def get_role_name(self):
        return self.role

    def get_child_count(self):
        return len(self.children)

    def get_child_at_index(self, index):
        return self.children[index]

    def get_state_set(self):
        return self.states

    def get_action_iface(self):
        return None

    def get_editable_text_iface(self):
        return None

    def get_text_iface(self):
        return None

    def get_component_iface(self):
        return None

    def get_process_id(self):
        return self.pid

    def get_extents(self, coord_type):
        return True, 10, 20, 100, 30


def build_desktop():
    app = FakeNode("Test App", "application", children=[FakeNode("frame", "frame")])
    return FakeNode("desktop", "desktop frame", children=[app])


class TestSynchronousDiagnostics(unittest.TestCase):
    def test_available_true_with_fake_desktop(self):
        desktop = build_desktop()
        controller = AccessibilityController(desktop_root=desktop)
        self.assertTrue(controller.available())

    def test_status_reports_applications_and_count(self):
        desktop = build_desktop()
        controller = AccessibilityController(desktop_root=desktop)
        status = controller.status()
        self.assertTrue(status["available"])
        self.assertEqual(status["application_count"], 1)
        self.assertIsNone(status["error"])

    def test_available_false_when_atspi_unavailable(self):
        controller = AccessibilityController()
        with patch(
            "astra.computer_control.accessibility._load_atspi",
            side_effect=AccessibilityUnavailable("no typelib"),
        ):
            self.assertFalse(controller.available())
            status = controller.status()
            self.assertFalse(status["available"])
            self.assertEqual(status["application_count"], 0)

    def test_status_never_raises_on_listing_failure(self):
        desktop = build_desktop()
        controller = AccessibilityController(desktop_root=desktop)

        def boom():
            raise RuntimeError("dbus down")

        controller._list_applications = boom  # type: ignore[attr-defined]
        status = controller.status()
        self.assertTrue(status["available"])
        self.assertEqual(status["applications"], [])
        self.assertIn("dbus down", status["error"])


class TestGuardOwnershipHardening(unittest.IsolatedAsyncioTestCase):
    async def test_stack_refuses_already_closed_guard(self):
        guard = AtspiGuard()
        guard.close()
        with self.assertRaises(ValueError):
            ComputerControlStack(guard=guard)

    async def test_closed_guard_reports_closed_in_snapshot(self):
        guard = AtspiGuard()
        guard.close()
        self.assertTrue(guard.closed)
        snap = guard.snapshot()
        self.assertTrue(snap["closed"])
        self.assertFalse(snap["available"])

    async def test_reopen_restores_after_close(self):
        guard = AtspiGuard()
        guard.close()
        guard.reopen()
        self.assertFalse(guard.closed)
        self.assertTrue(guard.available)
        outcome = await guard.run(lambda: asyncio.sleep(0, result=7))
        self.assertTrue(outcome.ok)
        self.assertEqual(outcome.value, 7)


class TestConcurrentShutdown(unittest.IsolatedAsyncioTestCase):
    async def test_concurrent_aclose_returns_already_closed(self):
        stack = ComputerControlStack()
        first, second = await asyncio.gather(stack.aclose(), stack.aclose())
        statuses = {first["status"], second["status"]}
        self.assertEqual(statuses, {"closed", "already_closed"})
        self.assertTrue(stack.closed)

    async def test_new_calls_refused_while_draining(self):
        gate = threading.Event()
        # Use a real controller tree that blocks on a gate via a custom guard path:
        # build a guard and a controller whose find blocks.
        guard = AtspiGuard(concurrency=1, acquire_timeout=0.1, operation_timeout=5.0)

        class BlockingController:
            def __init__(self, guard):
                self.guard = guard
                self.started = threading.Event()

            async def find(self, **kwargs):
                self.started.set()
                await asyncio.to_thread(gate.wait, 10)
                return {"status": "success", "matches": [], "found": False}

            def stop_event_monitor(self):
                return {"status": "success"}

        controller = BlockingController(guard)
        stack = ComputerControlStack(accessibility=controller, guard=guard)

        in_flight = asyncio.create_task(controller.find())
        self.assertTrue(await wait_until(controller.started.is_set))

        # Close guard directly (simulating shutdown start): new calls refused.
        guard.close()
        refused = await guard.run(lambda: asyncio.sleep(0, result=1))
        self.assertFalse(refused.ok)
        self.assertEqual(refused.status, "unavailable")
        self.assertEqual(refused.reason, "closed")

        gate.set()
        await in_flight
        report = await stack.aclose(drain_timeout=5.0)
        self.assertTrue(report["drained"])
        self.assertEqual(report["outstanding"], 0)

    async def test_cancellation_during_shutdown_keeps_slot_until_worker_returns(self):
        gate = threading.Event()
        guard = AtspiGuard(concurrency=1, acquire_timeout=0.1, operation_timeout=5.0)

        async def worker():
            await guard.run(lambda: asyncio.to_thread(gate.wait, 10))
            return "done"

        task = asyncio.create_task(worker())
        self.assertTrue(await wait_until(lambda: guard.outstanding == 1))

        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task

        # Slot still held by orphaned worker.
        self.assertEqual(guard.outstanding, 1)

        # Close + drain must not cancel the thread; outstanding stays until gate set.
        guard.close()
        drain_task = asyncio.create_task(guard.drain(timeout=0.2))
        drained = await drain_task
        self.assertFalse(drained)
        self.assertEqual(guard.outstanding, 1)

        gate.set()
        self.assertTrue(await wait_until(lambda: guard.outstanding == 0))

    async def test_aclose_idempotent(self):
        stack = ComputerControlStack()
        first = await stack.aclose()
        second = await stack.aclose()
        self.assertEqual(first["status"], "closed")
        self.assertEqual(second["status"], "already_closed")


class TestEventMonitorSafety(unittest.TestCase):
    def test_stop_event_monitor_never_raises_without_monitor(self):
        from astra.computer_control.accessibility import AccessibilityController

        controller = AccessibilityController()
        result = controller.stop_event_monitor()
        self.assertEqual(result["status"], "success")

    def test_start_event_monitor_without_running_loop_returns_error(self):
        controller = AccessibilityController()
        # No running loop in sync context.
        result = controller.start_event_monitor(lambda payload: None)
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["reason"], "no_event_loop")


class TestGuardExclusionDocumentation(unittest.TestCase):
    def test_available_and_status_are_not_coroutines(self):
        import inspect

        self.assertFalse(inspect.iscoroutinefunction(AccessibilityController.available))
        self.assertFalse(inspect.iscoroutinefunction(AccessibilityController.status))
        self.assertFalse(inspect.iscoroutinefunction(AccessibilityController.start_event_monitor))
        self.assertFalse(inspect.iscoroutinefunction(AccessibilityController.stop_event_monitor))


if __name__ == "__main__":
    unittest.main()
