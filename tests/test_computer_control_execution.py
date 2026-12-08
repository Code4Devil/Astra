"""Tests for Phase 4 orchestrator M2: execution, verification and AT-SPI limits.

Everything runs on fakes: no AT-SPI session, no screenshot, no input injection.
The fakes return the same dictionaries/objects the real controllers return.
"""

import asyncio
import unittest

from astra.computer_control.orchestrator import (
    OUTCOME_FAILED,
    OUTCOME_UNCERTAIN,
    OUTCOME_VERIFIED,
    STATUS_BUSY,
    STATUS_CANCELLED,
    STATUS_EXECUTED,
    STATUS_OK,
    STATUS_REJECTED,
    STATUS_TIMEOUT,
    STATUS_UNAVAILABLE,
    STRATEGY_ACCESSIBILITY,
    STRATEGY_VISION,
    ActionExecutor,
    ActionVerifier,
    AtspiGuard,
    ExecutionResult,
    StepSpec,
    TaskExecutionContext,
    ToolSelector,
    publish_step_outcome,
)
from astra.events.events import (
    TaskStepCompleted,
    TaskStepExecuted,
    TaskStepFailed,
    TaskStepVerified,
)


# ---------------------------------------------------------------------------
# Fixtures mirroring the real controller payloads
# ---------------------------------------------------------------------------

class Clock:
    """Deterministic wall clock shared by selection, execution and verification."""

    def __init__(self, now: float = 1000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def element_node(role="push button", name="Send", actions=("click", "press"), path=(0, 2, 1), enabled=True, editable=None):
    ref = {"app": "Thunderbird", "pid": 4242, "path": list(path), "role": role, "name": name}
    states = {"enabled": enabled, "visible": True}
    if editable is not None:
        states["editable"] = editable
    return {
        "app": "Thunderbird",
        "pid": 4242,
        "path": list(path),
        "role": role,
        "name": name,
        "description": "",
        "states": states,
        "actions": list(actions),
        "bounds": {"x": 100, "y": 200, "width": 80, "height": 30},
        "has_children": False,
        "ref": ref,
    }


def find_success(*nodes):
    return {
        "status": "success",
        "app": "Thunderbird",
        "window": None,
        "matches": list(nodes),
        "found": bool(nodes),
        "truncated": False,
    }


def monitor_payload(name="DP-1", width=1920, height=1080):
    return {
        "name": name,
        "width": width,
        "height": height,
        "scale": 1.0,
        "x": 0,
        "y": 0,
        "transform": 0,
        "focused": True,
    }


def locate_payload(
    frame_hash="abc123",
    timestamp=1000.0,
    x=140,
    y=215,
    window_class="thunderbird",
    window_title="Inbox",
    confidence=0.91,
    includes_timestamp=True,
):
    frame = {
        "frame_hash": frame_hash,
        "age_seconds": 0.1,
        "window_class": window_class,
        "window_title": window_title,
    }
    if includes_timestamp:
        frame["timestamp"] = timestamp
    return {
        "status": "success",
        "found": True,
        "instruction": "Send",
        "monitor": monitor_payload(),
        "frame": frame,
        "candidates": [{"description": "blue Send button", "confidence": confidence}],
        "best": {
            "description": "blue Send button",
            "confidence": confidence,
            "bbox": {"x": 100, "y": 200, "width": 80, "height": 30},
            "desktop": {"x": x, "y": y},
        },
        "requires_clarification": False,
        "threshold": 0.55,
        "rejected": [],
    }


def locate_not_found():
    return {
        "status": "not_found",
        "found": False,
        "instruction": "Send",
        "monitor": monitor_payload(),
        "frame": {"frame_hash": "abc123", "age_seconds": 0.1, "timestamp": 1000.0},
        "candidates": [],
        "rejected": ["no candidate above threshold"],
        "requires_clarification": False,
        "message": "The target was not located in the current screenshot.",
    }


def locate_clarify():
    payload = locate_payload()
    payload["requires_clarification"] = True
    payload["best"] = None
    return payload


class FakeAccessibility:
    def __init__(
        self,
        find_result=None,
        info_result=None,
        invoke_result=None,
        set_text_result=None,
        focus_result=None,
        get_text_result=None,
    ):
        self.find_result = find_result if find_result is not None else find_success(element_node())
        self.info_result = (
            info_result if info_result is not None else {"status": "success", "element": element_node()}
        )
        self.invoke_result = invoke_result or {"status": "success", "message": "Invoked 'click'."}
        self.set_text_result = set_text_result or {
            "status": "success",
            "message": "Set text.",
            "detail": {"text": "hello", "verified": True},
        }
        self.focus_result = focus_result or {"status": "success", "message": "Focused."}
        self.get_text_result = get_text_result or {
            "status": "success",
            "detail": {"text": ""},
        }
        self.find_calls = []
        self.info_calls = []
        self.invoke_calls = []
        this = self

        class _Recorder:
            pass

        self._recorder = _Recorder()

    async def find(self, **kwargs):
        self.find_calls.append(kwargs)
        return self.find_result

    async def element_info(self, ref):
        self.info_calls.append(ref)
        return self.info_result

    async def invoke(self, ref, action=None):
        self.invoke_calls.append((ref, action))
        return self.invoke_result

    async def set_text(self, ref, text):
        self._recorder.set_text = (ref, text)
        return self.set_text_result

    async def focus(self, ref):
        self._recorder.focus = ref
        return self.focus_result

    async def get_text(self, ref):
        self._recorder.get_text = ref
        return self.get_text_result

    def calls(self, name):
        return getattr(self._recorder, name, None)


class FakeActuator:
    def __init__(self, click_result=None, type_result=None, keys_result=None, scroll_result=None):
        self.click_result = click_result or {"status": "success", "message": "Clicked."}
        self.type_result = type_result or {"status": "success", "message": "Typed."}
        self.keys_result = keys_result or {"status": "success", "message": "Keys sent."}
        self.scroll_result = scroll_result or {"status": "success", "message": "Scrolled."}
        self.clicks = []
        self.typed = []
        self.keys = []
        self.scrolls = []
        self.moves = []

    async def click(self, x=None, y=None, button="left", double=False):
        self.clicks.append({"x": x, "y": y, "button": button, "double": double})
        return self.click_result

    async def type_text(self, text, delay_ms=8):
        self.typed.append(text)
        return self.type_result

    async def send_keys(self, keys, repeat=1):
        self.keys.append({"keys": keys, "repeat": repeat})
        return self.keys_result

    async def scroll(self, direction="down", amount=3):
        self.scrolls.append({"direction": direction, "amount": amount})
        return self.scroll_result

    async def move_cursor(self, x, y):
        self.moves.append({"x": x, "y": y})
        return {"status": "success"}


class FakeVisual:
    def __init__(self, locate_results=None, verify_result=None):
        results = locate_results if locate_results is not None else [locate_payload()]
        self.locate_results = list(results)
        self.verify_result = verify_result or {
            "verified": True,
            "changed": True,
            "before_hash": "abc123",
            "after_hash": "def456",
            "monitor": "DP-1",
        }
        self.locate_calls = []
        self.verify_calls = []

    async def locate(self, instruction, window=None, **kwargs):
        self.locate_calls.append({"instruction": instruction, "window": window})
        if len(self.locate_results) > 1:
            return self.locate_results.pop(0)
        return self.locate_results[0]

    async def verify_change(self, before_hash, expected_change=True, monitor=None, window=None, delay=None):
        self.verify_calls.append(
            {"before_hash": before_hash, "monitor": monitor, "window": window}
        )
        return self.verify_result


class FakeHyprland:
    def __init__(self, active=None):
        self.active = active if active is not None else {
            "address": "0xabc",
            "class": "thunderbird",
            "title": "Inbox",
        }
        self.active_calls = 0

    async def get_active_window(self):
        self.active_calls += 1
        return self.active


class FakeLauncher:
    def __init__(self, result=None):
        self.result = result or {"status": "success", "message": "Launched."}
        self.calls = []

    async def execute(self, tool_name, arguments):
        self.calls.append((tool_name, arguments))
        return self.result


class FakeScreen:
    def __init__(self, text="", frame=None):
        self.text = text
        self.frame = frame
        self.capture_calls = 0

    async def capture_now(self, **kwargs):
        self.capture_calls += 1
        if self.frame is not None:
            return self.frame

        class _Frame:
            extracted_text = self.text

        return _Frame()


class FakeBus:
    def __init__(self):
        self.events = []

    async def publish(self, event):
        self.events.append(event)


def make_executor(accessibility=None, visual=None, actuator=None, **kwargs):
    clock = kwargs.pop("clock", Clock())
    selector = ToolSelector(
        accessibility=accessibility,
        visual=visual,
        clock=clock,
        guard=kwargs.get("guard"),
    )
    return ActionExecutor(
        accessibility=accessibility,
        visual=visual,
        actuator=actuator,
        selector=selector,
        clock=clock,
        **kwargs,
    )


def visual_only_executor(visual, actuator, **kwargs):
    clock = kwargs.pop("clock", Clock())
    kwargs.setdefault("hyprland", FakeHyprland())
    return ActionExecutor(
        accessibility=None,
        visual=visual,
        actuator=actuator,
        selector=ToolSelector(accessibility=None, visual=visual, clock=clock),
        clock=clock,
        **kwargs,
    )


# ---------------------------------------------------------------------------
# Semantic execution
# ---------------------------------------------------------------------------

class TestSemanticExecution(unittest.IsolatedAsyncioTestCase):
    async def test_semantic_click_dispatches_accessible_action(self):
        acc = FakeAccessibility()
        actuator = FakeActuator()
        executor = make_executor(accessibility=acc, actuator=actuator)

        result = await executor.execute(StepSpec(verb="click", target="Send"))

        self.assertEqual(result.status, STATUS_EXECUTED)
        self.assertTrue(result.dispatched)
        self.assertTrue(result.ok)
        self.assertEqual(result.strategy, STRATEGY_ACCESSIBILITY)
        self.assertEqual(len(acc.invoke_calls), 1)
        self.assertEqual(acc.invoke_calls[0][0].path, (0, 2, 1))
        # Resolved by the selector, then re-resolved immediately before acting.
        self.assertEqual(len(acc.info_calls), 2)
        self.assertEqual(actuator.clicks, [])

    async def test_semantic_click_rejects_stale_reference(self):
        acc = FakeAccessibility(
            info_result={"status": "error", "reason": "stale_element", "message": "Path changed."}
        )
        executor = make_executor(accessibility=acc, actuator=FakeActuator())

        result = await executor.execute(StepSpec(verb="click", target="Send"))

        self.assertEqual(result.status, STATUS_REJECTED)
        self.assertFalse(result.dispatched)
        self.assertEqual(result.reason, "stale_element")
        self.assertEqual(acc.invoke_calls, [])

    async def test_semantic_click_rejects_disabled_element(self):
        acc = FakeAccessibility(
            info_result={"status": "success", "element": element_node(enabled=False)}
        )
        executor = make_executor(accessibility=acc, actuator=FakeActuator())

        result = await executor.execute(StepSpec(verb="click", target="Send"))

        self.assertEqual(result.status, STATUS_REJECTED)
        self.assertEqual(result.reason, "not_actionable")
        self.assertEqual(acc.invoke_calls, [])

    async def test_semantic_set_text_passes_value(self):
        acc = FakeAccessibility(
            info_result={"status": "success", "element": element_node(role="entry", name="Subject", editable=True)}
        )
        executor = make_executor(accessibility=acc, actuator=FakeActuator())

        result = await executor.execute(
            StepSpec(verb="set_text", target="Subject", value="Quarterly report")
        )

        self.assertEqual(result.status, STATUS_EXECUTED)
        self.assertEqual(acc.calls("set_text")[1], "Quarterly report")

    async def test_semantic_type_text_focuses_then_types(self):
        acc = FakeAccessibility(
            info_result={"status": "success", "element": element_node(role="entry", name="Subject", editable=True)}
        )
        actuator = FakeActuator()
        executor = make_executor(accessibility=acc, actuator=actuator)

        result = await executor.execute(
            StepSpec(verb="type_text", target="Subject", value="hello world")
        )

        self.assertEqual(result.status, STATUS_EXECUTED)
        self.assertEqual(acc.calls("focus").path, (0, 2, 1))
        self.assertEqual(actuator.typed, ["hello world"])

    async def test_key_step_without_target_needs_no_selection(self):
        act = FakeActuator()
        executor = make_executor(accessibility=None, actuator=act)

        result = await executor.execute(StepSpec(verb="key", value="ctrl+s", amount=2))

        self.assertEqual(result.status, STATUS_EXECUTED)
        self.assertEqual(act.keys, [{"keys": "ctrl+s", "repeat": 2}])

    async def test_scroll_step_uses_amount_and_direction(self):
        act = FakeActuator()
        executor = make_executor(accessibility=None, actuator=act)

        result = await executor.execute(StepSpec(verb="scroll", value="up", amount=5))

        self.assertEqual(result.status, STATUS_EXECUTED)
        self.assertEqual(act.scrolls, [{"direction": "up", "amount": 5}])

    async def test_wait_step_uses_amount_seconds(self):
        executor = make_executor(actuator=FakeActuator())

        result = await executor.execute(StepSpec(verb="wait", amount=0))

        self.assertEqual(result.status, STATUS_EXECUTED)
        self.assertEqual(result.detail["waited_seconds"], 0.0)

    async def test_open_app_uses_existing_launcher(self):
        launcher = FakeLauncher()
        executor = ActionExecutor(app_launcher=launcher, clock=Clock())

        result = await executor.execute(StepSpec(verb="open_app", app="spotify"))

        self.assertEqual(result.status, STATUS_EXECUTED)
        self.assertEqual(launcher.calls[0][0], "app_launch")
        self.assertEqual(launcher.calls[0][1]["app_name"], "spotify")

    async def test_open_app_without_name_is_rejected(self):
        launcher = FakeLauncher()
        executor = ActionExecutor(app_launcher=launcher, clock=Clock())

        result = await executor.execute(StepSpec(verb="open_app"))

        self.assertEqual(result.status, STATUS_REJECTED)
        self.assertEqual(result.reason, "missing_app")
        self.assertEqual(launcher.calls, [])

    async def test_actuator_error_is_reported_as_error(self):
        actuator = FakeActuator(click_result={"status": "error", "message": "ydotool is down."})
        executor = visual_only_executor(FakeVisual(), actuator)

        result = await executor.execute(StepSpec(verb="click", target="Send"))

        self.assertEqual(result.status, "error")
        self.assertTrue(result.dispatched)
        self.assertFalse(result.ok)
        self.assertIn("ydotool", result.message)

    async def test_cancelled_task_dispatches_nothing(self):
        actuator = FakeActuator()
        executor = visual_only_executor(FakeVisual(), actuator)
        context = TaskExecutionContext(objective="send the mail")
        context.add_step(StepSpec(verb="click", target="Send"))
        context.cancel("user cancelled")

        result = await executor.execute(context.current_step, context=context)

        self.assertEqual(result.status, STATUS_CANCELLED)
        self.assertFalse(result.dispatched)
        self.assertEqual(actuator.clicks, [])


# ---------------------------------------------------------------------------
# Visual execution and coordinate safety
# ---------------------------------------------------------------------------

class TestVisualExecution(unittest.IsolatedAsyncioTestCase):
    async def test_visual_click_uses_validated_coordinates(self):
        actuator = FakeActuator()
        executor = visual_only_executor(FakeVisual(), actuator)

        result = await executor.execute(StepSpec(verb="click", target="Send"))

        self.assertEqual(result.status, STATUS_EXECUTED)
        self.assertEqual(result.strategy, STRATEGY_VISION)
        self.assertEqual(actuator.clicks, [{"x": 140, "y": 215, "button": "left", "double": False}])
        self.assertEqual(result.frame_hash, "abc123")
        self.assertEqual(result.monitor, "DP-1")

    async def test_stale_frame_is_rejected_without_clicking(self):
        stale = locate_payload(timestamp=990.0)
        actuator = FakeActuator()
        executor = visual_only_executor(FakeVisual([stale, stale]), actuator, clock=Clock(1000.0))

        result = await executor.execute(StepSpec(verb="click", target="Send"))

        self.assertEqual(result.status, STATUS_REJECTED)
        self.assertEqual(result.reason, "stale_selection")
        self.assertFalse(result.dispatched)
        self.assertEqual(actuator.clicks, [])

    async def test_stale_selection_is_relocalised_once(self):
        stale = locate_payload(timestamp=990.0, x=10, y=10)
        fresh = locate_payload(timestamp=1000.0, x=300, y=400)
        actuator = FakeActuator()
        visual = FakeVisual([stale, fresh])
        executor = visual_only_executor(visual, actuator, clock=Clock(1000.0))

        result = await executor.execute(StepSpec(verb="click", target="Send"))

        self.assertEqual(result.status, STATUS_EXECUTED)
        self.assertTrue(result.detail["relocalised"])
        self.assertEqual(len(visual.locate_calls), 2)
        self.assertEqual(actuator.clicks, [{"x": 300, "y": 400, "button": "left", "double": False}])

    async def test_window_identity_mismatch_blocks_the_click(self):
        payload = locate_payload(window_class="kitty", window_title="~")
        actuator = FakeActuator()
        executor = visual_only_executor(FakeVisual([payload, payload]), actuator)

        result = await executor.execute(StepSpec(verb="click", target="Send"))

        self.assertEqual(result.status, STATUS_REJECTED)
        self.assertEqual(result.reason, "window_changed")
        self.assertEqual(actuator.clicks, [])

    async def test_selection_without_frame_timestamp_is_unverifiable(self):
        payload = locate_payload(includes_timestamp=False)
        payload["frame"].pop("age_seconds", None)
        actuator = FakeActuator()
        executor = visual_only_executor(FakeVisual([payload, payload]), actuator)

        result = await executor.execute(StepSpec(verb="click", target="Send"))

        self.assertEqual(result.status, STATUS_REJECTED)
        self.assertEqual(result.reason, "unverifiable_selection")
        self.assertEqual(actuator.clicks, [])

    async def test_coordinate_outside_monitor_is_rejected(self):
        payload = locate_payload(x=5000, y=5000)
        actuator = FakeActuator()
        executor = visual_only_executor(FakeVisual([payload, payload]), actuator)

        result = await executor.execute(StepSpec(verb="click", target="Send"))

        self.assertEqual(result.status, STATUS_REJECTED)
        self.assertEqual(result.reason, "outside_monitor")
        self.assertEqual(actuator.clicks, [])

    async def test_frame_must_match_the_task_frame(self):
        actuator = FakeActuator()
        executor = visual_only_executor(FakeVisual(), actuator)
        context = TaskExecutionContext(objective="send the mail")
        context.add_step(StepSpec(verb="click", target="Send"))
        context.remember_frame("older-frame")

        result = await executor.execute(context.current_step, context=context)

        self.assertEqual(result.status, STATUS_REJECTED)
        self.assertEqual(result.reason, "stale_selection")
        self.assertEqual(actuator.clicks, [])

    async def test_ambiguous_target_is_never_clicked(self):
        actuator = FakeActuator()
        visual = FakeVisual([locate_clarify()])
        executor = visual_only_executor(visual, actuator)

        result = await executor.execute(StepSpec(verb="click", target="Submit"))

        self.assertEqual(result.status, STATUS_REJECTED)
        self.assertEqual(result.reason, "clarification_required")
        self.assertEqual(actuator.clicks, [])

    async def test_missing_target_produces_no_action(self):
        actuator = FakeActuator()
        executor = ActionExecutor(
            accessibility=None,
            visual=FakeVisual([locate_not_found()]),
            actuator=actuator,
            selector=ToolSelector(accessibility=None, visual=FakeVisual([locate_not_found()])),
            clock=Clock(),
        )

        result = await executor.execute(StepSpec(verb="click", target="Send"))

        self.assertEqual(result.status, STATUS_REJECTED)
        self.assertEqual(result.reason, "target_not_selected")
        self.assertEqual(actuator.clicks, [])

    async def test_double_click_value_sets_double_flag(self):
        actuator = FakeActuator()
        executor = visual_only_executor(FakeVisual(), actuator)

        result = await executor.execute(StepSpec(verb="click", target="Document", value="double"))

        self.assertEqual(result.status, STATUS_EXECUTED)
        self.assertTrue(actuator.clicks[0]["double"])

    async def test_visual_set_text_clicks_then_replaces(self):
        actuator = FakeActuator()
        executor = visual_only_executor(FakeVisual(), actuator)

        result = await executor.execute(
            StepSpec(verb="set_text", target="Search", value="astra")
        )

        self.assertEqual(result.status, STATUS_EXECUTED)
        self.assertEqual(len(actuator.clicks), 1)
        self.assertEqual(actuator.keys, [{"keys": "ctrl+a", "repeat": 1}])
        self.assertEqual(actuator.typed, ["astra"])

    async def test_visual_scroll_moves_pointer_without_clicking(self):
        actuator = FakeActuator()
        executor = visual_only_executor(FakeVisual(), actuator)

        result = await executor.execute(StepSpec(verb="scroll", target="Feed", value="down", amount=4))

        self.assertEqual(result.status, STATUS_EXECUTED)
        self.assertEqual(actuator.clicks, [])
        self.assertEqual(actuator.moves, [{"x": 140, "y": 215}])
        self.assertEqual(actuator.scrolls, [{"direction": "down", "amount": 4}])


# ---------------------------------------------------------------------------
# Verification
# ---------------------------------------------------------------------------

def executed_result(step, **kwargs):
    defaults = dict(
        strategy=STRATEGY_ACCESSIBILITY,
        status=STATUS_EXECUTED,
        dispatched=True,
        ok=True,
        frame_hash="abc123",
        monitor="DP-1",
    )
    defaults.update(kwargs)
    return ExecutionResult(step=step, **defaults)


class TestVerification(unittest.IsolatedAsyncioTestCase):
    async def test_screen_change_verified(self):
        step = StepSpec(verb="click", target="Send")
        visual = FakeVisual()
        verifier = ActionVerifier(visual=visual, clock=Clock())

        result = await verifier.verify(step, executed_result(step))

        self.assertEqual(result.outcome, OUTCOME_VERIFIED)
        self.assertEqual(result.method, "visual_diff")
        self.assertEqual(visual.verify_calls[0]["before_hash"], "abc123")

    async def test_unchanged_screen_fails(self):
        step = StepSpec(verb="click", target="Send")
        visual = FakeVisual(
            verify_result={
                "verified": False,
                "changed": False,
                "reason": "no_visible_change",
                "message": "The screen did not change after the action.",
            }
        )
        verifier = ActionVerifier(visual=visual, clock=Clock())

        result = await verifier.verify(step, executed_result(step))

        self.assertEqual(result.outcome, OUTCOME_FAILED)
        self.assertEqual(result.reason, "no_visible_change")

    async def test_capture_failure_is_uncertain_not_failed(self):
        step = StepSpec(verb="click", target="Send")
        visual = FakeVisual(
            verify_result={"verified": False, "reason": "capture_failed", "message": "grim missing"}
        )
        verifier = ActionVerifier(visual=visual, clock=Clock())

        result = await verifier.verify(step, executed_result(step))

        self.assertEqual(result.outcome, OUTCOME_UNCERTAIN)
        self.assertEqual(result.reason, "capture_failed")

    async def test_missing_baseline_frame_is_uncertain(self):
        step = StepSpec(verb="click", target="Send")
        verifier = ActionVerifier(visual=FakeVisual(), clock=Clock())

        result = await verifier.verify(step, executed_result(step, frame_hash=""))

        self.assertEqual(result.outcome, OUTCOME_UNCERTAIN)
        self.assertEqual(result.reason, "no_baseline_frame")

    async def test_not_dispatched_execution_never_verifies(self):
        step = StepSpec(verb="click", target="Send")
        verifier = ActionVerifier(visual=FakeVisual(), clock=Clock())
        execution = ExecutionResult(
            step=step, strategy=STRATEGY_VISION, status=STATUS_REJECTED, reason="stale_selection"
        )

        result = await verifier.verify(step, execution)

        self.assertEqual(result.outcome, OUTCOME_FAILED)
        self.assertEqual(result.reason, "not_dispatched")

    async def test_text_present_uses_accessibility_readback(self):
        step = StepSpec(
            verb="set_text", target="Subject", value="Quarterly report", expect="text_present",
            expect_text="Quarterly",
        )
        execution = executed_result(
            step,
            detail={"actuator": {"detail": {"text": "Quarterly report", "verified": True}}},
        )
        verifier = ActionVerifier(accessibility=FakeAccessibility(), clock=Clock())

        result = await verifier.verify(step, execution)

        self.assertEqual(result.outcome, OUTCOME_VERIFIED)
        self.assertEqual(result.method, "accessibility_readback")

    async def test_text_present_falls_back_to_ocr(self):
        step = StepSpec(verb="type_text", target="Search", value="astra", expect="text_present", expect_text="astra")
        execution = executed_result(step, strategy=STRATEGY_VISION)
        screen = FakeScreen(text="Search results for astra")
        verifier = ActionVerifier(screen=screen, clock=Clock())

        result = await verifier.verify(step, execution)

        self.assertEqual(result.outcome, OUTCOME_VERIFIED)
        self.assertEqual(result.method, "ocr")
        self.assertEqual(screen.capture_calls, 1)

    async def test_text_present_absent_in_ocr_fails(self):
        step = StepSpec(verb="type_text", target="Search", value="astra", expect="text_present", expect_text="astra")
        execution = executed_result(step, strategy=STRATEGY_VISION)
        verifier = ActionVerifier(screen=FakeScreen(text="No results"), clock=Clock())

        result = await verifier.verify(step, execution)

        self.assertEqual(result.outcome, OUTCOME_FAILED)
        self.assertEqual(result.reason, "text_missing")

    async def test_element_gone_verified_on_stale_reference(self):
        step = StepSpec(verb="click", target="OK", expect="element_gone")
        acc = FakeAccessibility(
            info_result={"status": "error", "reason": "stale_element", "message": "gone"}
        )
        execution = executed_result(step, element_ref=StepSpec(verb="click", target="OK"))
        verifier = ActionVerifier(accessibility=acc, clock=Clock())

        result = await verifier.verify(step, execution)

        self.assertEqual(result.outcome, OUTCOME_VERIFIED)
        self.assertEqual(result.reason, "element_gone")

    async def test_element_gone_fails_when_still_present(self):
        step = StepSpec(verb="click", target="OK", expect="element_gone")
        acc = FakeAccessibility()
        execution = executed_result(step, element_ref=StepSpec(verb="click", target="OK"))
        verifier = ActionVerifier(accessibility=acc, clock=Clock())

        result = await verifier.verify(step, execution)

        self.assertEqual(result.outcome, OUTCOME_FAILED)
        self.assertEqual(result.reason, "element_still_present")

    async def test_element_state_checks_named_state(self):
        step = StepSpec(verb="click", target="Mute", expect="element_state", expect_text="checked")
        acc = FakeAccessibility(
            info_result={
                "status": "success",
                "element": {**element_node(name="Mute"), "states": {"checked": True, "enabled": True}},
            }
        )
        execution = executed_result(step, element_ref=StepSpec(verb="click", target="Mute"))
        verifier = ActionVerifier(accessibility=acc, clock=Clock())

        result = await verifier.verify(step, execution)

        self.assertEqual(result.outcome, OUTCOME_VERIFIED)
        self.assertEqual(result.reason, "state_holds")

    async def test_window_changed_verified_against_baseline(self):
        step = StepSpec(verb="open_app", app="spotify", expect="window_changed", window="spotify")
        execution = executed_result(
            step,
            detail={"window_before": {"address": "0x1", "class": "kitty", "title": "~"}},
        )
        hyprland = FakeHyprland({"address": "0x2", "class": "Spotify", "title": "Spotify"})
        verifier = ActionVerifier(hyprland=hyprland, clock=Clock())

        result = await verifier.verify(step, execution)

        self.assertEqual(result.outcome, OUTCOME_VERIFIED)
        self.assertEqual(result.method, "window_identity")

    async def test_window_changed_fails_when_window_is_the_same(self):
        step = StepSpec(verb="open_app", app="spotify", expect="window_changed")
        execution = executed_result(
            step,
            detail={"window_before": {"address": "0x1", "class": "kitty", "title": "~"}},
        )
        verifier = ActionVerifier(hyprland=FakeHyprland({"address": "0x1", "class": "kitty", "title": "~"}), clock=Clock())

        result = await verifier.verify(step, execution)

        self.assertEqual(result.outcome, OUTCOME_FAILED)
        self.assertEqual(result.reason, "window_unchanged")

    async def test_wait_verification_is_a_timer_not_a_capture(self):
        step = StepSpec(verb="wait", amount=1)
        visual = FakeVisual()
        verifier = ActionVerifier(visual=visual, clock=Clock())

        result = await verifier.verify(step, executed_result(step))

        self.assertEqual(result.outcome, OUTCOME_VERIFIED)
        self.assertEqual(visual.verify_calls, [])


# ---------------------------------------------------------------------------
# Event semantics
# ---------------------------------------------------------------------------

class TestStepEventSemantics(unittest.IsolatedAsyncioTestCase):
    async def test_verified_step_publishes_executed_and_verified_only(self):
        bus = FakeBus()
        context = TaskExecutionContext(objective="send the mail")
        step = context.add_step(StepSpec(verb="click", target="Send"))
        execution = executed_result(step)
        verification = await ActionVerifier(visual=FakeVisual(), clock=Clock()).verify(step, execution)

        events = await publish_step_outcome(bus, context, step, execution, verification)

        kinds = [type(event).__name__ for event in bus.events]
        self.assertEqual(kinds, ["TaskStepExecuted", "TaskStepVerified"])
        self.assertNotIn("failed", events)
        self.assertIsInstance(bus.events[0], TaskStepExecuted)
        self.assertIsInstance(bus.events[1], TaskStepVerified)
        self.assertEqual(len(context.action_log), 1)
        self.assertTrue(context.action_log[0].verified)

    async def test_failed_verification_publishes_failed_event(self):
        bus = FakeBus()
        context = TaskExecutionContext(objective="send the mail")
        step = context.add_step(StepSpec(verb="click", target="Send"))
        execution = executed_result(step)
        verification = await ActionVerifier(
            visual=FakeVisual(verify_result={"verified": False, "changed": False, "reason": "no_visible_change"}),
            clock=Clock(),
        ).verify(step, execution)

        events = await publish_step_outcome(bus, context, step, execution, verification)

        self.assertIn("failed", events)
        self.assertIsInstance(events["failed"], TaskStepFailed)
        self.assertEqual(events["failed"].reason, "no_visible_change")
        self.assertNotIn("verified", events)
        self.assertFalse(context.action_log[0].verified)

    async def test_rejected_step_never_publishes_executed(self):
        bus = FakeBus()
        context = TaskExecutionContext(objective="send the mail")
        step = context.add_step(StepSpec(verb="click", target="Send"))
        execution = ExecutionResult(
            step=step, strategy=STRATEGY_VISION, status=STATUS_REJECTED, reason="stale_selection",
            message="Stale frame.",
        )

        events = await publish_step_outcome(bus, context, step, execution)

        kinds = [type(event).__name__ for event in bus.events]
        self.assertEqual(kinds, ["TaskStepFailed"])
        self.assertNotIn("executed", events)
        self.assertFalse(any(isinstance(event, TaskStepCompleted) for event in bus.events))

    async def test_telemetry_without_bus_still_records_action(self):
        context = TaskExecutionContext(objective="send the mail")
        step = context.add_step(StepSpec(verb="click", target="Send"))

        events = await publish_step_outcome(None, context, step, executed_result(step))

        # Executed without verification is not success: it is reported failed.
        self.assertIn("failed", events)
        self.assertNotIn("verified", events)
        self.assertEqual(len(context.action_log), 1)
        self.assertFalse(context.action_log[0].verified)


# ---------------------------------------------------------------------------
# AT-SPI guard: bounded concurrency, deadlines, circuit breaker
# ---------------------------------------------------------------------------

class TestAtspiGuard(unittest.IsolatedAsyncioTestCase):
    async def test_timeout_is_advisory_and_keeps_the_slot_until_worker_ends(self):
        guard = AtspiGuard(concurrency=1, acquire_timeout=0.05, operation_timeout=0.05)

        outcome = await guard.run(lambda: asyncio.sleep(0.2, result="late"))

        self.assertEqual(outcome.status, STATUS_TIMEOUT)
        self.assertTrue(outcome.admitted)
        # The abandoned call is still running, so its slot is still reserved.
        self.assertEqual(guard.snapshot()["outstanding"], 1)

        await asyncio.sleep(0.3)
        self.assertEqual(guard.snapshot()["outstanding"], 0)
        self.assertEqual(guard.snapshot()["timeouts"], 1)

    async def test_saturated_guard_refuses_to_queue(self):
        guard = AtspiGuard(concurrency=1, acquire_timeout=0.02, operation_timeout=5.0)
        slow = asyncio.ensure_future(guard.run(lambda: asyncio.sleep(0.2, result="ok")))
        await asyncio.sleep(0.02)

        outcome = await guard.run(lambda: asyncio.sleep(0, result="second"))

        self.assertEqual(outcome.status, STATUS_BUSY)
        self.assertFalse(outcome.admitted)
        await slow
        self.assertEqual(guard.snapshot()["outstanding"], 0)

    async def test_slot_is_released_when_worker_finishes(self):
        guard = AtspiGuard(concurrency=1, operation_timeout=0.05)
        await guard.run(lambda: asyncio.sleep(0.15, result="late"))
        await asyncio.sleep(0.25)

        outcome = await guard.run(lambda: asyncio.sleep(0, result="fresh"))

        self.assertEqual(outcome.status, STATUS_OK)
        self.assertEqual(outcome.value, "fresh")
        self.assertEqual(guard.snapshot()["outstanding"], 0)

    async def test_circuit_breaker_opens_and_then_recovers(self):
        clock = Clock()
        guard = AtspiGuard(
            concurrency=2,
            operation_timeout=1.0,
            failure_threshold=2,
            cooldown_seconds=10.0,
            clock=clock,
        )

        async def boom():
            raise RuntimeError("D-Bus exploded")

        for _ in range(2):
            outcome = await guard.run(boom)
            self.assertEqual(outcome.status, "error")

        blocked = await guard.run(lambda: asyncio.sleep(0, result="never"))
        self.assertEqual(blocked.status, STATUS_UNAVAILABLE)
        self.assertEqual(blocked.reason, "circuit_open")

        clock.advance(10.5)
        recovered = await guard.run(lambda: asyncio.sleep(0, result="ok"))
        self.assertEqual(recovered.status, STATUS_OK)
        self.assertEqual(recovered.value, "ok")

    async def test_guard_bounds_concurrency_to_its_limit(self):
        guard = AtspiGuard(concurrency=2, acquire_timeout=1.0, operation_timeout=5.0)
        peak = {"value": 0}

        async def worker():
            peak["value"] = max(peak["value"], guard.snapshot()["outstanding"])
            await asyncio.sleep(0.05)
            return "done"

        await asyncio.gather(*(guard.run(worker) for _ in range(6)))

        self.assertLessEqual(peak["value"], 2)

    async def test_selector_reports_unavailable_guard_and_still_uses_vision(self):
        clock = Clock()
        guard = AtspiGuard(concurrency=1, operation_timeout=0.05, failure_threshold=1, clock=clock)

        async def boom():
            raise RuntimeError("boom")

        await guard.run(boom)
        self.assertEqual(guard.snapshot()["available"], False)

        visual = FakeVisual()
        selector = ToolSelector(accessibility=FakeAccessibility(), visual=visual, guard=guard, clock=clock)
        result = await selector.select(StepSpec(verb="click", target="Send"))

        self.assertEqual(result.strategy, STRATEGY_VISION)
        reasons = [attempt.get("reason") for attempt in result.attempts]
        self.assertIn("unavailable", reasons)


# ---------------------------------------------------------------------------
# Verification evidence hardening (audit fixes)
# ---------------------------------------------------------------------------

class TestVerificationEvidenceHardening(unittest.IsolatedAsyncioTestCase):
    @staticmethod
    def text_step():
        return StepSpec(
            verb="set_text",
            target="Subject",
            value="Quarterly report",
            expect="text_present",
            expect_text="Quarterly",
        )

    @staticmethod
    def text_execution(step, text, verified="absent"):
        payload = {"text": text}
        if verified != "absent":
            payload["verified"] = verified
        return executed_result(
            step,
            detail={"actuator": {"detail": payload}},
            element_ref=StepSpec(verb="click", target="Subject"),
        )

    async def test_readback_without_verified_flag_is_not_trusted(self):
        step = self.text_step()
        execution = self.text_execution(step, "Quarterly report")
        acc = FakeAccessibility(
            get_text_result={"status": "success", "detail": {"text": "something else"}}
        )

        result = await ActionVerifier(accessibility=acc, clock=Clock()).verify(step, execution)

        self.assertNotEqual(result.outcome, OUTCOME_VERIFIED)
        self.assertEqual(result.reason, "text_missing")
        self.assertEqual(result.method, "accessibility")

    async def test_readback_marked_none_is_not_trusted(self):
        step = self.text_step()
        execution = self.text_execution(step, "Quarterly report", verified=None)
        acc = FakeAccessibility(
            get_text_result={"status": "success", "detail": {"text": "something else"}}
        )

        result = await ActionVerifier(accessibility=acc, clock=Clock()).verify(step, execution)

        self.assertNotEqual(result.outcome, OUTCOME_VERIFIED)
        self.assertEqual(result.reason, "text_missing")
        self.assertEqual(result.method, "accessibility")

    async def test_readback_marked_false_is_not_trusted(self):
        step = self.text_step()
        execution = self.text_execution(step, "Quarterly report", verified=False)
        acc = FakeAccessibility(
            get_text_result={"status": "success", "detail": {"text": "something else"}}
        )

        result = await ActionVerifier(accessibility=acc, clock=Clock()).verify(step, execution)

        self.assertNotEqual(result.outcome, OUTCOME_VERIFIED)
        self.assertEqual(result.reason, "text_missing")

    async def test_get_text_verifies_after_unverified_readback(self):
        step = self.text_step()
        execution = self.text_execution(step, "Quarterly report", verified=None)
        acc = FakeAccessibility(
            get_text_result={"status": "success", "detail": {"text": "Quarterly report v2"}}
        )

        result = await ActionVerifier(accessibility=acc, clock=Clock()).verify(step, execution)

        self.assertEqual(result.outcome, OUTCOME_VERIFIED)
        self.assertEqual(result.method, "accessibility")

    async def test_ocr_verifies_when_accessibility_cannot_read(self):
        step = self.text_step()
        execution = self.text_execution(step, "Quarterly report", verified=None)
        acc = FakeAccessibility(get_text_result={"status": "error", "reason": "no_text"})
        screen = FakeScreen(text="Subject: Quarterly report")

        result = await ActionVerifier(accessibility=acc, screen=screen, clock=Clock()).verify(
            step, execution
        )

        self.assertEqual(result.outcome, OUTCOME_VERIFIED)
        self.assertEqual(result.method, "ocr")

    async def test_no_reliable_source_is_uncertain(self):
        step = self.text_step()
        execution = executed_result(step)  # no element reference

        result = await ActionVerifier(clock=Clock()).verify(step, execution)

        self.assertEqual(result.outcome, OUTCOME_UNCERTAIN)
        self.assertEqual(result.reason, "verifier_unavailable")

    async def test_screen_change_uses_pinned_task_frame(self):
        step = StepSpec(verb="click", target="Send")
        execution = executed_result(step, frame_hash="")
        context = TaskExecutionContext(objective="send the mail")
        context.remember_frame("pinned-frame")
        visual = FakeVisual()

        result = await ActionVerifier(visual=visual, clock=Clock()).verify(
            step, execution, context
        )

        self.assertEqual(result.outcome, OUTCOME_VERIFIED)
        self.assertEqual(visual.verify_calls[0]["before_hash"], "pinned-frame")
        self.assertEqual(result.evidence["baseline_source"], "context")

    async def test_screen_change_without_any_baseline_is_uncertain(self):
        step = StepSpec(verb="click", target="Send")
        execution = executed_result(step, frame_hash="")
        context = TaskExecutionContext(objective="send the mail")

        result = await ActionVerifier(visual=FakeVisual(), clock=Clock()).verify(
            step, execution, context
        )

        self.assertEqual(result.outcome, OUTCOME_UNCERTAIN)
        self.assertEqual(result.reason, "no_baseline_frame")

    async def test_element_state_without_state_data_is_uncertain(self):
        step = StepSpec(verb="click", target="Mute", expect="element_state")
        acc = FakeAccessibility(
            info_result={
                "status": "success",
                "element": {**element_node(name="Mute"), "states": {}},
            }
        )
        execution = executed_result(step, element_ref=StepSpec(verb="click", target="Mute"))

        result = await ActionVerifier(accessibility=acc, clock=Clock()).verify(step, execution)

        self.assertEqual(result.outcome, OUTCOME_UNCERTAIN)
        self.assertEqual(result.reason, "no_state_data")

    async def test_element_state_still_fails_when_explicitly_disabled(self):
        step = StepSpec(verb="click", target="Mute", expect="element_state")
        acc = FakeAccessibility(
            info_result={
                "status": "success",
                "element": {
                    **element_node(name="Mute"),
                    "states": {"enabled": False, "visible": True},
                },
            }
        )
        execution = executed_result(step, element_ref=StepSpec(verb="click", target="Mute"))

        result = await ActionVerifier(accessibility=acc, clock=Clock()).verify(step, execution)

        self.assertEqual(result.outcome, OUTCOME_FAILED)
        self.assertEqual(result.reason, "state_missing")


class TestDeclaredExpectationSemantics(unittest.IsolatedAsyncioTestCase):
    async def test_declared_expectation_is_not_verified_evidence(self):
        step = StepSpec(verb="click", target="Send", expect="none")
        execution = executed_result(step)

        result = await ActionVerifier(visual=FakeVisual(), clock=Clock()).verify(step, execution)

        self.assertTrue(result.verified)
        self.assertTrue(result.declared)
        self.assertFalse(result.counts_as_verified)

    async def test_declared_expectation_publishes_only_executed(self):
        bus = FakeBus()
        context = TaskExecutionContext(objective="send the mail")
        step = context.add_step(StepSpec(verb="click", target="Send", expect="none"))
        execution = executed_result(step)
        verification = await ActionVerifier(visual=FakeVisual(), clock=Clock()).verify(
            step, execution
        )

        events = await publish_step_outcome(bus, context, step, execution, verification)

        kinds = [type(event).__name__ for event in bus.events]
        self.assertEqual(kinds, ["TaskStepExecuted"])
        self.assertNotIn("verified", events)
        self.assertNotIn("failed", events)
        self.assertFalse(context.action_log[0].verified)


# ---------------------------------------------------------------------------
# Window baselines must be captured before dispatch
# ---------------------------------------------------------------------------

NEW_WINDOW = {"address": "0x2", "class": "Spotify", "title": "Spotify"}
OLD_WINDOW = {"address": "0x1", "class": "kitty", "title": "~"}


class SwitchingLauncher:
    def __init__(self, hyprland, new_window=NEW_WINDOW):
        self.hyprland = hyprland
        self.new_window = new_window

    async def execute(self, tool_name, arguments):
        self.hyprland.active = self.new_window
        return {"status": "success", "message": "Launched."}


class SwitchingActuator(FakeActuator):
    def __init__(self, hyprland, new_window=NEW_WINDOW, **kwargs):
        super().__init__(**kwargs)
        self.hyprland = hyprland
        self.new_window = new_window

    async def send_keys(self, keys, repeat=1):
        result = await super().send_keys(keys, repeat)
        self.hyprland.active = self.new_window
        return result

    async def scroll(self, direction="down", amount=3):
        result = await super().scroll(direction, amount)
        self.hyprland.active = self.new_window
        return result


class TestWindowBaselineOrdering(unittest.IsolatedAsyncioTestCase):
    async def test_open_app_baseline_is_captured_before_dispatch(self):
        hyprland = FakeHyprland(dict(OLD_WINDOW))
        executor = ActionExecutor(
            app_launcher=SwitchingLauncher(hyprland), hyprland=hyprland, clock=Clock()
        )
        step = StepSpec(
            verb="open_app", app="spotify", expect="window_changed", window="spotify"
        )

        execution = await executor.execute(step)

        self.assertEqual(execution.status, STATUS_EXECUTED)
        self.assertEqual(execution.detail["window_before"]["class"], "kitty")
        verification = await ActionVerifier(hyprland=hyprland, clock=Clock()).verify(
            step, execution
        )
        self.assertEqual(verification.outcome, OUTCOME_VERIFIED)
        self.assertEqual(verification.reason, "window_changed")
        self.assertEqual(verification.evidence["before"], ("kitty", "~"))

    async def test_key_baseline_is_captured_before_dispatch(self):
        hyprland = FakeHyprland(dict(OLD_WINDOW))
        executor = ActionExecutor(
            actuator=SwitchingActuator(hyprland), hyprland=hyprland, clock=Clock()
        )
        step = StepSpec(
            verb="key", value="ctrl+t", expect="window_changed", window="spotify"
        )

        execution = await executor.execute(step)

        self.assertEqual(execution.detail["window_before"]["class"], "kitty")
        verification = await ActionVerifier(hyprland=hyprland, clock=Clock()).verify(
            step, execution
        )
        self.assertEqual(verification.outcome, OUTCOME_VERIFIED)

    async def test_scroll_baseline_is_captured_before_dispatch(self):
        hyprland = FakeHyprland(dict(OLD_WINDOW))
        executor = ActionExecutor(
            actuator=SwitchingActuator(hyprland), hyprland=hyprland, clock=Clock()
        )
        step = StepSpec(
            verb="scroll", value="down", amount=2, expect="window_changed", window="spotify"
        )

        execution = await executor.execute(step)

        self.assertEqual(execution.detail["window_before"]["class"], "kitty")
        verification = await ActionVerifier(hyprland=hyprland, clock=Clock()).verify(
            step, execution
        )
        self.assertEqual(verification.outcome, OUTCOME_VERIFIED)


# ---------------------------------------------------------------------------
# Guard configuration: zero deadlines are rejected, not silently accepted
# ---------------------------------------------------------------------------

class TestGuardConfiguration(unittest.IsolatedAsyncioTestCase):
    def test_zero_acquire_timeout_is_rejected(self):
        with self.assertRaises(ValueError):
            AtspiGuard(acquire_timeout=0)

    def test_zero_operation_timeout_is_rejected(self):
        with self.assertRaises(ValueError):
            AtspiGuard(operation_timeout=0)

    def test_negative_timeouts_are_rejected(self):
        with self.assertRaises(ValueError):
            AtspiGuard(acquire_timeout=-1)
        with self.assertRaises(ValueError):
            AtspiGuard(operation_timeout=-0.5)

    async def test_positive_timeouts_still_admit_calls(self):
        guard = AtspiGuard(acquire_timeout=0.05, operation_timeout=0.5)

        outcome = await guard.run(lambda: asyncio.sleep(0, result="ok"))

        self.assertEqual(outcome.status, STATUS_OK)


if __name__ == "__main__":
    unittest.main()
