"""M3 tests: one shared ``AtspiGuard`` across every orchestrator component.

Structure:

* ownership — the stack creates/accepts exactly one guard and injects the same
  object into controller, selector, executor and verifier;
* coverage — every public async AT-SPI entry point of
  ``AccessibilityController`` passes through that guard, and no other module in
  ``src/astra`` issues pyatspi calls;
* shared limit — two *different* components contend for the one global
  concurrency budget;
* no nested deadlock — a guarded selector over a guarded controller at
  ``concurrency=1`` never acquires twice;
* real threads — timeout and cancellation keep capacity until the worker
  actually returns;
* lifecycle — ``close``/``drain``/``aclose`` and the async context manager;
* unavailable — a closed guard and a missing AT-SPI bus both stay reportable,
  and an unguarded controller behaves exactly as before.
"""

import asyncio
import inspect
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from astra.computer_control.accessibility import (
    AccessibilityController,
    AccessibilityUnavailable,
    ElementRef,
)
from astra.computer_control.orchestrator import (
    OUTCOME_UNCERTAIN,
    STATUS_EXECUTED,
    STRATEGY_ACCESSIBILITY,
    ActionVerifier,
    AtspiGuard,
    ComputerControlStack,
    ExecutionResult,
    StepSpec,
    ToolSelector,
)


async def wait_until(predicate, timeout=3.0, interval=0.01):
    """Polls ``predicate`` without blocking the loop."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        await asyncio.sleep(interval)
    return bool(predicate())


# ---------------------------------------------------------------------------
# Fake accessibility tree (same shape as the Phase 2 tests)
# ---------------------------------------------------------------------------

class FakeStateSet:
    def __init__(self, states):
        self.states = {state.replace("_", "-").lower() for state in states}

    def contains(self, state_type):
        nick = getattr(state_type, "value_nick", str(state_type)).lower()
        return nick in self.states


class FakeText:
    def __init__(self, text=""):
        self.text = text

    def get_text(self, start, end):
        return self.text


class FakeEditable:
    def __init__(self, node):
        self.node = node

    def set_text_contents(self, text):
        self.node.text = text
        return True


class FakeAction:
    def __init__(self, node, names):
        self.node = node
        self.names = names

    def get_n_actions(self):
        return len(self.names)

    def get_action_name(self, index):
        return self.names[index]

    def do_action(self, index):
        self.node.invoked.append(self.names[index])
        return True


class FakeNode:
    def __init__(
        self,
        name,
        role,
        children=None,
        states=None,
        actions=None,
        text=None,
        editable=False,
        pid=4242,
        gate=None,
    ):
        self.name = name
        self.role = role
        self.children = list(children or [])
        self.states = FakeStateSet(states or ["ENABLED", "VISIBLE", "SHOWING", "SENSITIVE"])
        self.actions = FakeAction(self, list(actions or []))
        self.text = text
        self.editable = editable
        self.pid = pid
        self.gate = gate
        self.invoked = []

    def get_name(self):
        if self.gate is not None:
            self.gate.wait(10)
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
        return self.actions if self.actions.names else None

    def get_editable_text_iface(self):
        return FakeEditable(self) if self.editable else None

    def get_text_iface(self):
        return FakeText(self.text) if self.text is not None else None

    def get_component_iface(self):
        return None

    def get_process_id(self):
        return self.pid

    def get_extents(self, coord_type):
        return True, 10, 20, 100, 30

    def grab_focus(self):
        return True


def build_tree(gate=None):
    button = FakeNode("Save", "push button", actions=["click", "press"])
    entry = FakeNode("Name", "entry", text="", editable=True)
    checkbox = FakeNode("Enable", "check box", actions=["toggle"], states=["ENABLED", "CHECKED"])
    frame = FakeNode("Test Window", "frame", children=[button, entry, checkbox])
    app = FakeNode("Test App", "application", children=[frame], gate=gate)
    desktop = FakeNode("desktop", "desktop frame", children=[app])
    return desktop, button, entry


def build_controller(guard=None, gate=None):
    desktop, button, entry = build_tree(gate=gate)
    return AccessibilityController(desktop_root=desktop, guard=guard), button, entry


class CountingGuard(AtspiGuard):
    """Real guard that also records every admission it is asked to arbitrate."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.calls = []

    async def run(self, factory):
        outcome = await super().run(factory)
        self.calls.append((outcome.status, outcome.nested))
        return outcome


# ---------------------------------------------------------------------------
# Ownership and dependency injection
# ---------------------------------------------------------------------------

class TestSharedGuardOwnership(unittest.TestCase):
    def test_every_component_uses_the_exact_same_guard(self):
        stack = ComputerControlStack()

        self.assertIs(stack.accessibility.guard, stack.guard)
        self.assertIs(stack.selector.guard, stack.guard)
        self.assertIs(stack.executor.guard, stack.guard)
        self.assertIs(stack.verifier.guard, stack.guard)
        self.assertIs(stack.executor.selector, stack.selector)
        self.assertIs(stack.executor.accessibility, stack.accessibility)
        self.assertIs(stack.verifier.accessibility, stack.accessibility)

    def test_supplied_guard_is_used_and_no_second_guard_is_built(self):
        guard = AtspiGuard(concurrency=3)
        with patch(
            "astra.computer_control.orchestrator.runtime.AtspiGuard",
            side_effect=AssertionError("the stack must not build a second guard"),
        ):
            stack = ComputerControlStack(guard=guard)

        self.assertIs(stack.guard, guard)
        self.assertEqual(stack.guard.concurrency, 3)
        self.assertIs(stack.selector.guard, guard)

    def test_unguarded_controller_gets_the_shared_guard_attached(self):
        controller, _, _ = build_controller(guard=None)
        self.assertIsNone(controller.guard)

        stack = ComputerControlStack(accessibility=controller)

        self.assertIs(controller.guard, stack.guard)
        self.assertIs(stack.selector.accessibility, controller)

    def test_controller_owned_by_a_different_guard_is_rejected(self):
        controller, _, _ = build_controller(guard=AtspiGuard(concurrency=1))

        with self.assertRaises(ValueError):
            ComputerControlStack(accessibility=controller, guard=AtspiGuard(concurrency=1))

    def test_executor_reuses_the_stack_selector_instead_of_building_one(self):
        stack = ComputerControlStack()

        self.assertIs(stack.executor._selector(), stack.selector)
        self.assertIs(stack.executor._selector().guard, stack.guard)


# ---------------------------------------------------------------------------
# Coverage: every AT-SPI entry point goes through the shared guard
# ---------------------------------------------------------------------------

class TestControllerEntryPointCoverage(unittest.IsolatedAsyncioTestCase):
    async def test_every_public_async_entry_point_is_guarded(self):
        guard = CountingGuard()
        controller, _, _ = build_controller(guard=guard)
        button = ElementRef.from_dict(
            (await controller.find(role="button", name="Save", app="Test App"))["matches"][0][
                "ref"
            ]
        )
        entry = ElementRef.from_dict(
            (await controller.find(role="textfield", app="Test App"))["matches"][0]["ref"]
        )
        guard.calls.clear()

        await controller.list_applications()
        await controller.snapshot(app="Test App")
        await controller.find(role="button", name="Save", app="Test App")
        await controller.element_info(button)
        await controller.invoke(button)
        await controller.set_text(entry, "Astra")
        await controller.get_text(entry)
        await controller.focus(button)

        self.assertEqual(len(guard.calls), 8)
        self.assertTrue(all(status == "ok" for status, _ in guard.calls))
        self.assertFalse(any(nested for _, nested in guard.calls))
        self.assertEqual(guard.outstanding, 0)

    async def test_refusal_surfaces_as_an_operational_reason(self):
        guard = AtspiGuard(concurrency=1, acquire_timeout=0.05, operation_timeout=5.0)
        controller, _, _ = build_controller(guard=guard)
        release = asyncio.Event()

        async def occupy():
            await guard.run(lambda: release.wait())

        holder = asyncio.create_task(occupy())
        self.assertTrue(await wait_until(lambda: guard.outstanding == 1))

        refused = await controller.find(name="Save")

        self.assertEqual(refused["status"], "error")
        self.assertEqual(refused["reason"], "busy")
        release.set()
        await holder
        self.assertEqual(guard.outstanding, 0)

    def test_only_the_controller_issues_pyatspi_calls(self):
        root = Path(__file__).resolve().parents[1] / "src" / "astra"
        offenders = sorted(
            str(path.relative_to(root))
            for path in root.rglob("*.py")
            if path.name != "accessibility.py"
            and "Atspi." in path.read_text(encoding="utf-8")
        )
        self.assertEqual(offenders, [])

    def test_controller_async_entry_points_are_the_documented_set(self):
        entry_points = sorted(
            name
            for name in dir(AccessibilityController)
            if not name.startswith("_")
            and inspect.iscoroutinefunction(getattr(AccessibilityController, name))
        )
        self.assertEqual(
            entry_points,
            [
                "element_info",
                "find",
                "focus",
                "get_text",
                "invoke",
                "list_applications",
                "set_text",
                "snapshot",
            ],
        )


class BlockingAccessibility:
    """Two distinct components share this fake; it blocks real threads."""

    def __init__(self):
        self.gate = threading.Event()
        self.started = threading.Event()
        self.live = 0
        self.peak = 0
        self._lock = threading.Lock()

    async def _call(self, payload):
        with self._lock:
            self.live += 1
            self.peak = max(self.peak, self.live)
        self.started.set()
        try:
            await asyncio.to_thread(self.gate.wait, 10)
        finally:
            with self._lock:
                self.live -= 1
        return payload

    async def find(self, **kwargs):
        return await self._call({"status": "success", "matches": [], "found": False})

    async def element_info(self, ref):
        return await self._call({"status": "error", "reason": "stale_element", "message": "gone"})


class TestSharedLimitAcrossComponents(unittest.IsolatedAsyncioTestCase):
    async def test_one_worker_blocks_a_second_component_globally(self):
        guard = AtspiGuard(concurrency=1, acquire_timeout=0.1, operation_timeout=5.0)
        accessibility = BlockingAccessibility()
        selector = ToolSelector(accessibility=accessibility, guard=guard)
        verifier = ActionVerifier(accessibility=accessibility, guard=guard)
        step = StepSpec(verb="click", target="Save")
        gone = StepSpec(verb="click", target="Save", expect="element_gone")
        execution = ExecutionResult(
            step=gone,
            strategy=STRATEGY_ACCESSIBILITY,
            status=STATUS_EXECUTED,
            dispatched=True,
            ok=True,
            element_ref=object(),
        )

        selection_task = asyncio.create_task(selector.select(step))
        try:
            self.assertTrue(await wait_until(accessibility.started.is_set))

            result = await verifier.verify(gone, execution)

            self.assertEqual(result.outcome, OUTCOME_UNCERTAIN)
            self.assertEqual(result.reason, "atspi_busy")
            self.assertEqual(accessibility.peak, 1, "only one worker may run at a time")
        finally:
            accessibility.gate.set()

        selection = await selection_task
        self.assertFalse(selection.selected)
        self.assertEqual(guard.outstanding, 0)

    async def test_nested_guarded_selector_over_guarded_controller_does_not_deadlock(self):
        guard = AtspiGuard(concurrency=1, acquire_timeout=0.1, operation_timeout=5.0)
        controller, _, _ = build_controller(guard=guard)
        selector = ToolSelector(accessibility=controller, guard=guard)

        selection = await selector.select(StepSpec(verb="click", target="Save"))

        self.assertEqual(selection.status, "selected")
        self.assertEqual(selection.strategy, STRATEGY_ACCESSIBILITY)
        self.assertIsNotNone(selection.element_ref)
        self.assertEqual(guard.snapshot()["busy_events"], 0)
        self.assertEqual(guard.outstanding, 0)
        self.assertEqual(guard.snapshot()["completed"], 2)


# ---------------------------------------------------------------------------
# Timeout / cancellation with real worker threads
# ---------------------------------------------------------------------------

class TestCapacityWithRealWorkers(unittest.IsolatedAsyncioTestCase):
    async def test_timeout_keeps_capacity_until_the_worker_returns(self):
        gate = threading.Event()
        guard = AtspiGuard(concurrency=1, acquire_timeout=0.1, operation_timeout=0.1)
        controller, _, _ = build_controller(guard=guard, gate=gate)

        result = await controller.find(name="Save")

        self.assertEqual(result["status"], "error")
        self.assertEqual(result["reason"], "timeout")
        self.assertEqual(guard.outstanding, 1, "the worker still holds the slot")

        refused = await controller.find(name="Save")
        self.assertEqual(refused["reason"], "busy")

        gate.set()
        self.assertTrue(await wait_until(lambda: guard.outstanding == 0))
        recovered = await controller.find(name="Save")
        self.assertTrue(recovered["found"])

    async def test_cancellation_keeps_capacity_until_the_worker_returns(self):
        gate = threading.Event()
        guard = AtspiGuard(concurrency=1, acquire_timeout=0.1, operation_timeout=5.0)
        controller, _, _ = build_controller(guard=guard, gate=gate)

        task = asyncio.create_task(controller.find(name="Save"))
        self.assertTrue(await wait_until(lambda: guard.outstanding == 1))

        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task

        self.assertEqual(guard.outstanding, 1)
        refused = await controller.find(name="Save")
        self.assertEqual(refused["reason"], "busy")

        gate.set()
        self.assertTrue(await wait_until(lambda: guard.outstanding == 0))
        self.assertTrue((await controller.find(name="Save"))["found"])


# ---------------------------------------------------------------------------
# Lifecycle
# ---------------------------------------------------------------------------

class TestGuardLifecycle(unittest.IsolatedAsyncioTestCase):
    async def test_close_refuses_new_calls_and_acose_drains(self):
        gate = threading.Event()
        guard = AtspiGuard(concurrency=1, acquire_timeout=0.1, operation_timeout=5.0)
        controller, _, _ = build_controller(guard=guard, gate=gate)
        stack = ComputerControlStack(accessibility=controller, guard=guard)

        in_flight = asyncio.create_task(controller.find(name="Save"))
        self.assertTrue(await wait_until(lambda: guard.outstanding == 1))

        stack.guard.close()
        self.assertFalse(stack.guard_status()["available"])
        refused = await controller.find(name="Save")
        self.assertEqual(refused["reason"], "unavailable")

        gate.set()
        report = await stack.aclose(drain_timeout=5.0)

        self.assertEqual(
            report, {"status": "closed", "drained": True, "outstanding": 0}
        )
        self.assertTrue(stack.closed)
        self.assertTrue((await in_flight).get("found"))

    async def test_acose_is_idempotent(self):
        stack = ComputerControlStack()

        first = await stack.aclose()
        second = await stack.aclose()

        self.assertEqual(first["status"], "closed")
        self.assertEqual(second["status"], "already_closed")
        self.assertEqual(second["outstanding"], 0)

    async def test_async_context_manager_closes_the_guard(self):
        guard = AtspiGuard()
        stack = ComputerControlStack(guard=guard)

        async with stack as entered:
            self.assertIs(entered, stack)
            self.assertFalse(entered.closed)

        self.assertTrue(stack.closed)
        self.assertTrue(guard.closed)
        self.assertEqual(
            (await stack.accessibility.find(name="Save"))["reason"], "unavailable"
        )

    async def test_guard_can_be_reopened_after_close(self):
        guard = AtspiGuard()
        guard.close()
        guard.reopen()

        self.assertTrue(guard.available)
        self.assertEqual((await guard.run(lambda: asyncio.sleep(0, result=1))).value, 1)


# ---------------------------------------------------------------------------
# AT-SPI unavailable, with and without a guard
# ---------------------------------------------------------------------------

class TestUnavailableBackend(unittest.IsolatedAsyncioTestCase):
    async def test_guarded_controller_still_reports_unavailable(self):
        controller = AccessibilityController(guard=AtspiGuard())

        with patch(
            "astra.computer_control.accessibility._load_atspi",
            side_effect=AccessibilityUnavailable("no typelib"),
        ):
            result = await controller.find(name="Save")

        self.assertEqual(result["status"], "error")
        self.assertEqual(result["reason"], "unavailable")

    async def test_unguarded_controller_keeps_its_previous_behaviour(self):
        controller, _, _ = build_controller(guard=None)

        self.assertIsNone(controller.guard)
        found = await controller.find(role="button", name="Save", app="Test App")
        self.assertTrue(found["found"])


if __name__ == "__main__":
    unittest.main()
