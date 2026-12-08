"""
Tests for the Phase 4 computer-control orchestrator (M1).

Everything runs on fakes: no AT-SPI session, no screenshot, no input injection.
The fakes return the same dictionaries the real ``AccessibilityController`` and
``VisualController`` return, so the selection policy is exercised end to end
without touching the desktop.
"""

import asyncio
import dataclasses
import time
import unittest

from astra.computer_control.orchestrator import (
    MAX_OBSERVATIONS,
    STATUS_NEEDS_CLARIFICATION,
    STATUS_NOT_FOUND,
    STATUS_SELECTED,
    STRATEGY_ACCESSIBILITY,
    STRATEGY_NONE,
    STRATEGY_VISION,
    ActionLogEntry,
    StepSpec,
    TaskCancelled,
    TaskExecutionContext,
    TaskExpired,
    ToolSelector,
)
from astra.events.events import TaskStepCompleted, TaskStepFailed, TaskStepStarted


# ---------------------------------------------------------------------------
# Fixtures mirroring the real controller payloads
# ---------------------------------------------------------------------------

def element_node(role="push button", name="Send", actions=("click", "press"), path=(0, 2, 1), enabled=True):
    """One node as produced by ``AccessibilityController._info``."""
    ref = {"app": "Thunderbird", "pid": 4242, "path": list(path), "role": role, "name": name}
    return {
        "app": "Thunderbird",
        "pid": 4242,
        "path": list(path),
        "role": role,
        "name": name,
        "description": "",
        "states": {"enabled": enabled, "visible": True},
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


def find_unavailable():
    return {"status": "error", "reason": "unavailable", "message": "AT-SPI bus not reachable."}


def locate_success(confidence=0.91, description="blue Send button", with_best=True):
    best = None
    if with_best:
        best = {
            "description": description,
            "confidence": confidence,
            "bbox": {"x": 100, "y": 200, "width": 80, "height": 30},
            "desktop": {"x": 140, "y": 215},
        }
    return {
        "status": "success",
        "found": True,
        "instruction": "Send",
        "monitor": {"name": "DP-1"},
        "frame": {
            "frame_hash": "abc123",
            "age_seconds": 0.12,
            "window_class": "thunderbird",
            "window_title": "Inbox",
        },
        "candidates": [best] if best else [],
        "best": best,
        "requires_clarification": not with_best,
        "threshold": 0.55,
        "rejected": [],
    }


def locate_not_found():
    return {
        "status": "not_found",
        "found": False,
        "instruction": "Send",
        "monitor": {"name": "DP-1"},
        "frame": {"frame_hash": "abc123", "age_seconds": 0.1},
        "candidates": [],
        "rejected": ["no candidate above threshold"],
        "requires_clarification": False,
        "message": "The target was not located in the current screenshot.",
    }


class FakeAccessibility:
    def __init__(self, find_result=None, info_result=None, find_delay=0.0):
        self.find_result = find_result if find_result is not None else find_success(element_node())
        self.info_result = info_result if info_result is not None else {"status": "success", "element": element_node()}
        self.find_delay = find_delay
        self.find_calls = []
        self.info_calls = []

    async def find(self, **kwargs):
        self.find_calls.append(kwargs)
        if self.find_delay:
            await asyncio.sleep(self.find_delay)
        return self.find_result

    async def element_info(self, ref):
        self.info_calls.append(ref)
        return self.info_result


class FakeVisual:
    def __init__(self, result=None):
        self.result = result if result is not None else locate_success()
        self.calls = []

    async def locate(self, instruction, window=None, monitor=None, min_confidence=None, include_ocr=True):
        self.calls.append({"instruction": instruction, "window": window})
        return self.result


# ---------------------------------------------------------------------------
# StepSpec / context
# ---------------------------------------------------------------------------

class TestStepSpec(unittest.TestCase):
    def test_step_spec_has_no_coordinate_fields(self):
        names = {f.name for f in dataclasses.fields(StepSpec)}
        for forbidden in ("x", "y", "dx", "dy", "to_x", "to_y", "bbox", "desktop"):
            self.assertNotIn(forbidden, names)

    def test_unknown_verb_rejected(self):
        with self.assertRaises(ValueError):
            StepSpec(verb="teleport")

    def test_verb_is_normalised(self):
        self.assertEqual(StepSpec(verb=" Click ").verb, "click")

    def test_text_present_requires_expect_text(self):
        with self.assertRaises(ValueError):
            StepSpec(verb="click", target="Send", expect="text_present")
        step = StepSpec(verb="click", target="Send", expect="text_present", expect_text="Sent")
        self.assertEqual(step.to_dict()["expect_text"], "Sent")

    def test_unknown_expectation_rejected(self):
        with self.assertRaises(ValueError):
            StepSpec(verb="click", target="Send", expect="vibes")


class TestTaskExecutionContext(unittest.TestCase):
    def test_defaults_and_identity(self):
        ctx = TaskExecutionContext(objective="Send the draft email")
        self.assertTrue(ctx.task_id.startswith("dt-"))
        self.assertEqual(ctx.status, "pending")  # no plan attached yet
        ctx.add_step(StepSpec(verb="click", target="Send"))
        self.assertEqual(ctx.status, "running")
        self.assertFalse(ctx.is_expired)
        self.assertGreater(ctx.remaining_seconds(), 0)

    def test_empty_objective_rejected(self):
        with self.assertRaises(ValueError):
            TaskExecutionContext(objective="   ")

    def test_timeout_is_clamped(self):
        self.assertEqual(TaskExecutionContext(objective="x", timeout_seconds=0).timeout_seconds, 1.0)
        self.assertEqual(
            TaskExecutionContext(objective="x", timeout_seconds=99999).timeout_seconds, 600.0
        )

    def test_expiry_raises(self):
        ctx = TaskExecutionContext(objective="x", timeout_seconds=5)
        ctx.created_at = time.time() - 10
        self.assertTrue(ctx.is_expired)
        self.assertEqual(ctx.status, "expired")
        with self.assertRaises(TaskExpired):
            ctx.raise_if_stopped()

    def test_cancel_is_idempotent_and_reports_reason(self):
        ctx = TaskExecutionContext(objective="x")
        ctx.cancel("user pressed stop")
        ctx.cancel("ignored second reason")
        self.assertTrue(ctx.is_cancelled)
        self.assertEqual(ctx.cancel_reason, "user pressed stop")
        self.assertEqual(ctx.status, "cancelled")
        with self.assertRaises(TaskCancelled):
            ctx.raise_if_stopped()

    def test_step_progress(self):
        ctx = TaskExecutionContext(
            objective="Open settings and disable telemetry",
            steps=[StepSpec(verb="click", target="Settings"), StepSpec(verb="click", target="Privacy")],
        )
        self.assertEqual(ctx.current_step.target, "Settings")
        self.assertEqual(ctx.steps_completed, 0)
        ctx.advance_step()
        self.assertEqual(ctx.current_step.target, "Privacy")
        ctx.advance_step()
        self.assertTrue(ctx.is_complete)
        self.assertEqual(ctx.status, "complete")
        self.assertIsNone(ctx.current_step)

    def test_observations_are_bounded(self):
        ctx = TaskExecutionContext(objective="x")
        for index in range(MAX_OBSERVATIONS + 5):
            ctx.record_observation("window", {"index": index})
        self.assertEqual(len(ctx.observations), MAX_OBSERVATIONS)
        self.assertEqual(ctx.observations[-1]["payload"]["index"], MAX_OBSERVATIONS + 4)

    def test_frame_and_window_identity(self):
        ctx = TaskExecutionContext(objective="x")
        ctx.remember_frame("hash-1", {"class": "thunderbird", "title": "Inbox"})
        self.assertTrue(ctx.frame_is_current("hash-1"))
        self.assertFalse(ctx.frame_is_current("hash-2"))
        self.assertEqual(ctx.window_identity["class"], "thunderbird")

    def test_action_log_and_serialisation(self):
        ctx = TaskExecutionContext(objective="Send the draft", steps=[StepSpec(verb="click", target="Send")])
        ctx.record_action(
            ActionLogEntry(
                step_index=0,
                verb="click",
                target="Send",
                strategy="accessibility",
                status="verified",
                verified=True,
                duration_ms=12.5,
                detail={"element": "Send button"},
            )
        )
        payload = ctx.to_dict()
        self.assertEqual(payload["actions"][0]["status"], "verified")
        self.assertTrue(payload["actions"][0]["verified"])
        self.assertEqual(payload["current_step"]["target"], "Send")
        self.assertEqual(payload["step_count"], 1)


# ---------------------------------------------------------------------------
# ToolSelector
# ---------------------------------------------------------------------------

class TestToolSelector(unittest.IsolatedAsyncioTestCase):
    def make_selector(self, accessibility=None, visual=None, atspi_timeout=5.0):
        return ToolSelector(
            accessibility=accessibility if accessibility is not None else FakeAccessibility(),
            visual=visual if visual is not None else FakeVisual(),
            atspi_timeout=atspi_timeout,
        )

    async def test_semantic_selection_prefers_atspi(self):
        accessibility = FakeAccessibility()
        visual = FakeVisual()
        selector = self.make_selector(accessibility, visual)

        result = await selector.select(StepSpec(verb="click", target="Send"))

        self.assertTrue(result.selected)
        self.assertEqual(result.status, STATUS_SELECTED)
        self.assertEqual(result.strategy, STRATEGY_ACCESSIBILITY)
        self.assertIsNotNone(result.element_ref)
        self.assertEqual(result.element_ref.name, "Send")
        self.assertEqual(result.element_ref.role, "push button")
        # Vision must not be consulted when AT-SPI answered cleanly.
        self.assertEqual(visual.calls, [])
        # The match was re-resolved through the staleness check.
        self.assertEqual(len(accessibility.info_calls), 1)

    async def test_semantic_selection_does_not_expose_coordinates(self):
        result = await self.make_selector().select(StepSpec(verb="click", target="Send"))
        payload = result.to_dict()
        self.assertNotIn("visual", payload)
        self.assertNotIn("bounds", payload["element"])
        self.assertNotIn("desktop", payload["element"])

    async def test_find_is_called_with_actionable_filter(self):
        accessibility = FakeAccessibility()
        selector = self.make_selector(accessibility)
        await selector.select(StepSpec(verb="click", target="Send", app="Thunderbird", role="push button"))

        call = accessibility.find_calls[0]
        self.assertEqual(call["name"], "Send")
        self.assertEqual(call["role"], "push button")
        self.assertEqual(call["app"], "Thunderbird")
        self.assertTrue(call["require_action"])
        self.assertFalse(call["exact"])

    async def test_ambiguous_accessibility_matches_fall_back_to_vision(self):
        accessibility = FakeAccessibility(
            find_result=find_success(element_node(name="Send"), element_node(name="Send all", path=(0, 2, 3)))
        )
        visual = FakeVisual()
        result = await self.make_selector(accessibility, visual).select(
            StepSpec(verb="click", target="Send")
        )

        self.assertTrue(result.selected)
        self.assertEqual(result.strategy, STRATEGY_VISION)
        self.assertEqual(result.attempts[0]["reason"], "ambiguous_matches")
        self.assertEqual(result.attempts[0]["match_count"], 2)
        self.assertEqual(len(visual.calls), 1)

    async def test_ambiguous_without_valid_visual_is_clarification(self):
        accessibility = FakeAccessibility(
            find_result=find_success(element_node(name="Send"), element_node(name="Send all", path=(0, 2, 3)))
        )
        visual = FakeVisual(locate_success(with_best=False, confidence=0.31))
        result = await self.make_selector(accessibility, visual).select(
            StepSpec(verb="click", target="Send")
        )

        self.assertFalse(result.selected)
        self.assertEqual(result.status, STATUS_NEEDS_CLARIFICATION)
        self.assertEqual(result.strategy, STRATEGY_NONE)
        self.assertIsNone(result.element_ref)
        self.assertIsNone(result.visual)

    async def test_non_actionable_element_falls_back_to_vision(self):
        accessibility = FakeAccessibility(find_result=find_success(element_node(actions=())))
        visual = FakeVisual()
        result = await self.make_selector(accessibility, visual).select(
            StepSpec(verb="click", target="Send")
        )

        self.assertEqual(result.strategy, STRATEGY_VISION)
        self.assertEqual(
            [a["reason"] for a in result.attempts if a["strategy"] == STRATEGY_ACCESSIBILITY],
            ["not_actionable"],
        )

    async def test_disabled_element_falls_back_to_vision(self):
        accessibility = FakeAccessibility(
            find_result=find_success(element_node(enabled=False)),
            info_result={"status": "success", "element": element_node(enabled=False)},
        )
        result = await self.make_selector(accessibility, FakeVisual()).select(
            StepSpec(verb="click", target="Send")
        )
        self.assertEqual(result.strategy, STRATEGY_VISION)

    async def test_stale_element_falls_back_to_vision(self):
        accessibility = FakeAccessibility(
            info_result={
                "status": "error",
                "reason": "stale_element",
                "message": "Element at [0, 2, 1] is now named 'Archive'.",
            }
        )
        visual = FakeVisual()
        result = await self.make_selector(accessibility, visual).select(
            StepSpec(verb="click", target="Send")
        )

        self.assertTrue(result.selected)
        self.assertEqual(result.strategy, STRATEGY_VISION)
        stale = [a for a in result.attempts if a["reason"] == "stale_element"]
        self.assertEqual(len(stale), 1)
        self.assertIn("Archive", stale[0]["message"])

    async def test_accessibility_unavailable_falls_back_to_vision(self):
        accessibility = FakeAccessibility(find_result=find_unavailable())
        result = await self.make_selector(accessibility, FakeVisual()).select(
            StepSpec(verb="click", target="Send")
        )
        self.assertEqual(result.strategy, STRATEGY_VISION)
        self.assertEqual(result.attempts[0]["reason"], "unavailable")

    async def test_accessibility_timeout_is_advisory_and_falls_back(self):
        accessibility = FakeAccessibility(find_delay=0.5)
        selector = self.make_selector(accessibility, FakeVisual(), atspi_timeout=0.05)

        started = time.monotonic()
        result = await selector.select(StepSpec(verb="click", target="Send"))
        elapsed = time.monotonic() - started

        self.assertEqual(result.strategy, STRATEGY_VISION)
        self.assertEqual(result.attempts[0]["reason"], "timeout")
        self.assertLess(elapsed, 0.4, "the selector must not wait for a blocked AT-SPI call")
        # The abandoned worker keeps running; nothing claims it was cancelled.
        await asyncio.sleep(0.6)
        self.assertEqual(len(accessibility.find_calls), 1)

    async def test_low_visual_confidence_is_never_selected(self):
        accessibility = FakeAccessibility(find_result=find_unavailable())
        visual = FakeVisual(locate_success(with_best=False, confidence=0.2))
        result = await self.make_selector(accessibility, visual).select(
            StepSpec(verb="click", target="Send")
        )

        self.assertFalse(result.selected)
        self.assertEqual(result.status, STATUS_NEEDS_CLARIFICATION)
        self.assertIn("requires_clarification", [a["reason"] for a in result.attempts])

    async def test_visual_clarification_wins_even_with_a_candidate(self):
        # A controller that flags ambiguity must never be overridden by "best".
        ambiguous = locate_success(confidence=0.99)
        ambiguous["requires_clarification"] = True
        accessibility = FakeAccessibility(find_result=find_unavailable())
        result = await self.make_selector(accessibility, FakeVisual(ambiguous)).select(
            StepSpec(verb="click", target="Send")
        )

        self.assertFalse(result.selected)
        self.assertEqual(result.status, STATUS_NEEDS_CLARIFICATION)
        self.assertIsNone(result.visual)

    async def test_both_strategies_fail_returns_not_found(self):
        accessibility = FakeAccessibility(find_result=find_success())
        visual = FakeVisual(locate_not_found())
        result = await self.make_selector(accessibility, visual).select(
            StepSpec(verb="click", target="Send")
        )

        self.assertFalse(result.selected)
        self.assertEqual(result.status, STATUS_NOT_FOUND)
        self.assertEqual(result.strategy, STRATEGY_NONE)
        self.assertEqual(
            [a["strategy"] for a in result.attempts],
            [STRATEGY_ACCESSIBILITY, STRATEGY_VISION],
        )
        self.assertEqual(result.attempts[0]["reason"], "no_match")
        self.assertEqual(result.attempts[1]["reason"], "not_found")

    async def test_missing_controllers_report_unavailable(self):
        selector = ToolSelector(accessibility=None, visual=None)
        result = await selector.select(StepSpec(verb="click", target="Send"))
        self.assertEqual(result.status, STATUS_NOT_FOUND)
        self.assertEqual([a["reason"] for a in result.attempts], ["unavailable", "unavailable"])

    async def test_semantic_disabled_skips_straight_to_vision(self):
        accessibility = FakeAccessibility(find_result=find_unavailable())
        visual = FakeVisual()
        result = await self.make_selector(accessibility, visual).select(
            StepSpec(verb="click", target="Send", allow_semantic=False)
        )
        self.assertEqual(accessibility.find_calls, [])
        self.assertEqual(result.strategy, STRATEGY_VISION)

    async def test_vision_disabled_prevents_visual_selection(self):
        accessibility = FakeAccessibility(find_result=find_unavailable())
        visual = FakeVisual()
        result = await self.make_selector(accessibility, visual).select(
            StepSpec(verb="click", target="Send", allow_vision=False)
        )
        self.assertEqual(visual.calls, [])
        self.assertEqual(result.status, STATUS_NOT_FOUND)
        self.assertIn("disabled", [a["reason"] for a in result.attempts])

    async def test_visual_selection_keeps_freshness_proof(self):
        accessibility = FakeAccessibility(find_result=find_unavailable())
        result = await self.make_selector(accessibility, FakeVisual()).select(
            StepSpec(verb="click", target="Send")
        )

        self.assertEqual(result.strategy, STRATEGY_VISION)
        self.assertEqual(result.frame_hash, "abc123")
        payload = result.to_dict()["visual"]
        self.assertEqual(payload["frame"]["frame_hash"], "abc123")
        self.assertEqual(payload["best"]["desktop"], {"x": 140, "y": 215})
        self.assertEqual(payload["best"]["confidence"], 0.91)


# ---------------------------------------------------------------------------
# Events (additive, task-step lifecycle)
# ---------------------------------------------------------------------------

class TestTaskStepEvents(unittest.TestCase):
    def test_step_started_serialises(self):
        event = TaskStepStarted(task_id="dt-1", step_index=0, verb="click", target="Send", strategy="accessibility")
        payload = event.to_dict()
        self.assertEqual(payload["event_type"], "task_step_started")
        self.assertEqual(payload["task_id"], "dt-1")
        self.assertEqual(payload["strategy"], "accessibility")
        self.assertEqual(payload["source"], "computer_control.orchestrator")

    def test_step_completed_and_failed_are_additive(self):
        completed = TaskStepCompleted(
            task_id="dt-1", step_index=1, verb="set_text", target="Search", strategy="vision",
            verified=True, duration_ms=42.0, detail={"frame_hash": "abc123"},
        )
        failed = TaskStepFailed(
            task_id="dt-1", step_index=2, verb="click", target="Delete", strategy="accessibility",
            reason="verification_failed", message="The dialog did not open.", retryable=True,
        )
        self.assertTrue(completed.to_dict()["verified"])
        self.assertEqual(completed.to_dict()["detail"]["frame_hash"], "abc123")
        self.assertEqual(failed.to_dict()["reason"], "verification_failed")
        self.assertTrue(failed.to_dict()["retryable"])

    def test_existing_task_events_unchanged(self):
        from astra.events.events import TaskCompleted, TaskCreated, TaskFailed

        created = TaskCreated(task_id="t", tool_name="desktop_task")
        self.assertEqual(created.event_type_name(), "task_created")
        self.assertEqual(TaskCompleted().source, "orchestrator")
        self.assertEqual(TaskFailed().source, "orchestrator")


if __name__ == "__main__":
    unittest.main()
