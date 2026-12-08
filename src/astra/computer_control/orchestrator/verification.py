"""Action verification for desktop objectives (Phase 4, M2).

An actuator accepting an action proves only that input was sent. This module
decides whether a step actually achieved its declared expectation, and it
distinguishes three outcomes on purpose:

* ``verified`` — positive evidence the expectation holds.
* ``failed`` — positive evidence it does not hold (the screen did not change,
  the element is still present, the text is absent, ...).
* ``uncertain`` — no evidence either way: a missing dependency, a capture that
  failed, or a check that cannot be expressed. ``uncertain`` is never reported
  as success.

Checks reuse the Phase 1-3 implementations and never duplicate a capture: the
screen-change check delegates to ``VisualController.verify_change`` (which
captures once), and the OCR text fallback captures at most one frame.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Dict, Optional, Tuple

from astra.computer_control.orchestrator.atspi_guard import AtspiGuard, AtspiOutcome
from astra.computer_control.orchestrator.context import StepSpec, TaskExecutionContext
from astra.computer_control.orchestrator.execution import ExecutionResult

logger = logging.getLogger("astra.computer_control.orchestrator.verification")

OUTCOME_VERIFIED = "verified"
OUTCOME_FAILED = "failed"
OUTCOME_UNCERTAIN = "uncertain"

#: ``method`` of a step that declared no observable expectation. Such a result is
#: never treated as evidence (see :attr:`VerificationResult.counts_as_verified`).
METHOD_DECLARATION = "declaration"

DEFAULT_VERIFICATION_WAIT_SECONDS = 0.0

#: ``verify_change`` failures that mean "we could not look", not "nothing changed".
UNCERTAIN_CHANGE_REASONS = frozenset(
    {"capture_failed", "monitor_unavailable", "window_unavailable"}
)


@dataclass
class VerificationResult:
    """Outcome of one verification check."""

    step: StepSpec
    expectation: str
    outcome: str = OUTCOME_UNCERTAIN
    reason: str = ""
    message: str = ""
    method: str = ""
    evidence: Dict[str, Any] = field(default_factory=dict)
    duration_ms: float = 0.0

    @property
    def verified(self) -> bool:
        return self.outcome == OUTCOME_VERIFIED

    @property
    def failed(self) -> bool:
        return self.outcome == OUTCOME_FAILED

    @property
    def uncertain(self) -> bool:
        return self.outcome == OUTCOME_UNCERTAIN

    @property
    def declared(self) -> bool:
        """True when the step asked for no observable expectation (``none``)."""
        return self.method == METHOD_DECLARATION

    @property
    def counts_as_verified(self) -> bool:
        """Positive evidence only.

        Declaring ``expect="none"`` satisfies the contract without checking
        anything, so it must not surface as a verified step; callers that
        publish success events must use this property, not :attr:`verified`.
        """
        return self.verified and not self.declared

    def to_dict(self) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "verb": self.step.verb,
            "expectation": self.expectation,
            "outcome": self.outcome,
            "method": self.method,
            "counts_as_verified": self.counts_as_verified,
            "duration_ms": round(self.duration_ms, 1),
        }
        if self.reason:
            payload["reason"] = self.reason
        if self.message:
            payload["message"] = self.message
        if self.evidence:
            payload["evidence"] = dict(self.evidence)
        return payload


class ActionVerifier:
    """Evaluates a step's expectation against fresh evidence."""

    def __init__(
        self,
        accessibility: Optional[Any] = None,
        visual: Optional[Any] = None,
        screen: Optional[Any] = None,
        hyprland: Optional[Any] = None,
        guard: Optional[AtspiGuard] = None,
        clock: Any = None,
    ) -> None:
        self.accessibility = accessibility
        self.visual = visual
        self.screen = screen
        self.hyprland = hyprland
        self.guard = guard
        import time as _time

        self._clock = clock or _time.time

    # ------------------------------------------------------------------ public
    async def verify(
        self,
        step: StepSpec,
        execution: ExecutionResult,
        context: Optional[TaskExecutionContext] = None,
    ) -> VerificationResult:
        """Checks ``step.expect`` for a step the executor already dispatched."""
        started = self._clock()
        expectation = step.expect

        if not execution.should_verify:
            return self._make(
                step,
                expectation,
                OUTCOME_FAILED,
                started=started,
                reason="not_dispatched",
                message=(
                    "No action was accepted by the desktop, so the expected "
                    "outcome cannot hold."
                ),
                method="execution",
                evidence={
                    "execution_status": execution.status,
                    "execution_reason": execution.reason or None,
                    "dispatched": execution.dispatched,
                },
            )

        try:
            if expectation == "none":
                # Satisfied by declaration only: nothing was observed, so the
                # result must not be read (or published) as positive evidence.
                return self._make(
                    step,
                    expectation,
                    OUTCOME_VERIFIED,
                    started=started,
                    reason="no_expectation",
                    message=(
                        "The step declared no observable expectation; this is not "
                        "evidence that anything happened."
                    ),
                    method=METHOD_DECLARATION,
                )
            if expectation == "any_change" and step.verb == "wait":
                return self._make(
                    step,
                    expectation,
                    OUTCOME_VERIFIED,
                    started=started,
                    reason="time_elapsed",
                    message="The wait completed for its full duration.",
                    method="timer",
                    evidence={"waited_seconds": execution.detail.get("waited_seconds")},
                )
            if expectation == "window_changed":
                return await self._verify_window_changed(step, execution, context, started)
            if expectation in ("any_change", "screen_changed"):
                return await self._verify_screen_change(step, execution, context, started)
            if expectation == "text_present":
                return await self._verify_text(step, execution, started)
            if expectation == "element_state":
                return await self._verify_element_state(step, execution, started)
            if expectation == "element_gone":
                return await self._verify_element_gone(step, execution, started)
            return self._make(
                step,
                expectation,
                OUTCOME_UNCERTAIN,
                started=started,
                reason="unsupported_expectation",
                message=f"No verifier is implemented for '{expectation}'.",
            )
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("verification_error verb=%s error=%s", step.verb, exc)
            return self._make(
                step,
                expectation,
                OUTCOME_UNCERTAIN,
                started=started,
                reason="verifier_error",
                message=str(exc),
            )

    # ------------------------------------------------------------- screen state
    async def _verify_screen_change(
        self,
        step: StepSpec,
        execution: ExecutionResult,
        context: Optional[TaskExecutionContext],
        started: float,
    ) -> VerificationResult:
        expectation = step.expect
        if self.visual is None:
            return self._make(
                step,
                expectation,
                OUTCOME_UNCERTAIN,
                started=started,
                reason="verifier_unavailable",
                message="No visual controller is configured to compare screens.",
            )
        # A semantic action carries no frame of its own; the frame the task
        # pinned before acting is a valid pre-action baseline for it.
        before_hash = execution.frame_hash or ""
        baseline_source = "execution" if before_hash else ""
        if not before_hash and context is not None:
            pinned = getattr(context, "frame_hash", "") or ""
            if pinned:
                before_hash = pinned
                baseline_source = "context"
        if not before_hash:
            return self._make(
                step,
                expectation,
                OUTCOME_UNCERTAIN,
                started=started,
                reason="no_baseline_frame",
                message=(
                    "Neither the action nor the task pinned a screenshot, so there "
                    "is no baseline to compare a new frame against."
                ),
            )
        result = await self.visual.verify_change(
            before_hash=before_hash,
            expected_change=True,
            monitor=execution.monitor,
            window=step.window or None,
        )
        if not isinstance(result, dict):
            return self._make(
                step,
                expectation,
                OUTCOME_UNCERTAIN,
                started=started,
                reason="invalid_verifier_response",
                message="The visual controller returned no comparison result.",
            )
        evidence = {
            "before_hash": before_hash,
            "baseline_source": baseline_source,
            "after_hash": result.get("after_hash"),
            "changed": result.get("changed"),
            "monitor": result.get("monitor") or execution.monitor,
        }
        if result.get("verified") is True:
            return self._make(
                step,
                expectation,
                OUTCOME_VERIFIED,
                started=started,
                reason="screen_changed",
                message="The screen changed after the action.",
                method="visual_diff",
                evidence=evidence,
            )
        reason = str(result.get("reason") or "no_visible_change")
        if reason in UNCERTAIN_CHANGE_REASONS:
            return self._make(
                step,
                expectation,
                OUTCOME_UNCERTAIN,
                started=started,
                reason=reason,
                message=str(result.get("message") or "The screen could not be compared."),
                method="visual_diff",
                evidence=evidence,
            )
        return self._make(
            step,
            expectation,
            OUTCOME_FAILED,
            started=started,
            reason=reason,
            message=str(
                result.get("message") or "The expected screen change was not observed."
            ),
            method="visual_diff",
            evidence=evidence,
        )

    async def _verify_window_changed(
        self,
        step: StepSpec,
        execution: ExecutionResult,
        context: Optional[TaskExecutionContext],
        started: float,
    ) -> VerificationResult:
        expectation = step.expect
        if self.hyprland is None:
            return self._make(
                step,
                expectation,
                OUTCOME_UNCERTAIN,
                started=started,
                reason="verifier_unavailable",
                message="No window service is configured to compare windows.",
            )
        before = execution.detail.get("window_before")
        if not before and context is not None:
            before = context.window_identity or None
        if not before:
            return self._make(
                step,
                expectation,
                OUTCOME_UNCERTAIN,
                started=started,
                reason="no_window_baseline",
                message="The window before the action was never recorded.",
            )
        try:
            active = await self.hyprland.get_active_window()
        except Exception as exc:
            return self._make(
                step,
                expectation,
                OUTCOME_UNCERTAIN,
                started=started,
                reason="window_unavailable",
                message=f"Could not read the active window: {exc}",
            )
        if not active:
            return self._make(
                step,
                expectation,
                OUTCOME_UNCERTAIN,
                started=started,
                reason="window_unavailable",
                message="There is no active window to compare.",
            )

        before_identity = (before.get("address"), before.get("class"), before.get("title"))
        after_identity = (active.get("address"), active.get("class"), active.get("title"))
        evidence = {
            "before": before_identity[1:],
            "after": after_identity[1:],
        }
        if before_identity == after_identity:
            return self._make(
                step,
                expectation,
                OUTCOME_FAILED,
                started=started,
                reason="window_unchanged",
                message="The active window did not change.",
                method="window_identity",
                evidence=evidence,
            )
        if step.window:
            needle = step.window.strip().lower()
            haystack = f"{active.get('class', '')} {active.get('title', '')}".lower()
            if needle not in haystack:
                return self._make(
                    step,
                    expectation,
                    OUTCOME_FAILED,
                    started=started,
                    reason="unexpected_window",
                    message=(
                        f"The active window is '{active.get('title') or active.get('class')}', "
                        f"not '{step.window}'."
                    ),
                    method="window_identity",
                    evidence=evidence,
                )
        return self._make(
            step,
            expectation,
            OUTCOME_VERIFIED,
            started=started,
            reason="window_changed",
            message="The active window changed as expected.",
            method="window_identity",
            evidence=evidence,
        )

    # --------------------------------------------------------------------- text
    async def _verify_text(
        self,
        step: StepSpec,
        execution: ExecutionResult,
        started: float,
    ) -> VerificationResult:
        expectation = step.expect
        needle = (step.expect_text or "").strip()
        if not needle:
            return self._make(
                step,
                expectation,
                OUTCOME_UNCERTAIN,
                started=started,
                reason="missing_expected_text",
                message="expect='text_present' has no text to look for.",
            )

        # 1. The accessibility read-back of the action itself (set_text reads the
        #    field back), but only when the controller marked it as a real
        #    read-back. ``AccessibilityController._set_text`` falls back to echoing
        #    the requested text with ``verified: None`` when the widget exposes no
        #    Text interface, so the text alone proves nothing.
        payload_detail = ((execution.detail.get("actuator") or {}).get("detail")) or {}
        readback = payload_detail.get("text") if isinstance(payload_detail, dict) else None
        readback_verified = (
            payload_detail.get("verified") if isinstance(payload_detail, dict) else None
        )
        if isinstance(readback, str) and readback_verified is True:
            matched = needle.lower() in readback.lower()
            return self._make(
                step,
                expectation,
                OUTCOME_VERIFIED if matched else OUTCOME_FAILED,
                started=started,
                reason="text_matches" if matched else "text_missing",
                message=(
                    "The element now contains the expected text."
                    if matched
                    else "The element does not contain the expected text."
                ),
                method="accessibility_readback",
                evidence={
                    "expected": needle,
                    "observed": readback[:400],
                    "readback_verified": True,
                },
            )

        # 2. Read the element again through AT-SPI.
        if execution.element_ref is not None and self.accessibility is not None:
            info, failure = await self._atspi(
                lambda: self.accessibility.get_text(execution.element_ref)
            )
            if failure is not None:
                return self._make(
                    step,
                    expectation,
                    OUTCOME_UNCERTAIN,
                    started=started,
                    reason=f"atspi_{failure.status}",
                    message=failure.message
                    or "The text could not be read from the accessibility tree.",
                    method="accessibility",
                    evidence={"atspi": failure.to_dict()},
                )
            if isinstance(info, dict) and info.get("status") == "success":
                observed = str((info.get("detail") or {}).get("text") or "")
                matched = needle.lower() in observed.lower()
                return self._make(
                    step,
                    expectation,
                    OUTCOME_VERIFIED if matched else OUTCOME_FAILED,
                    started=started,
                    reason="text_matches" if matched else "text_missing",
                    message=(
                        "The element now contains the expected text."
                        if matched
                        else "The element does not contain the expected text."
                    ),
                    method="accessibility",
                    evidence={"expected": needle, "observed": observed[:400]},
                )

        # 3. OCR of one fresh frame.
        if self.screen is None:
            return self._make(
                step,
                expectation,
                OUTCOME_UNCERTAIN,
                started=started,
                reason="verifier_unavailable",
                message="No screen capture is configured to read text visually.",
            )
        try:
            frame = await self.screen.capture_now(force_ocr=True)
        except Exception as exc:
            return self._make(
                step,
                expectation,
                OUTCOME_UNCERTAIN,
                started=started,
                reason="capture_failed",
                message=f"The screen could not be captured: {exc}",
                method="ocr",
            )
        if frame is None:
            return self._make(
                step,
                expectation,
                OUTCOME_UNCERTAIN,
                started=started,
                reason="capture_failed",
                message="No screenshot was available to read text from.",
                method="ocr",
            )
        observed = str(getattr(frame, "extracted_text", "") or "")
        if not observed:
            return self._make(
                step,
                expectation,
                OUTCOME_UNCERTAIN,
                started=started,
                reason="no_ocr_text",
                message="The screenshot contained no readable text.",
                method="ocr",
            )
        matched = needle.lower() in observed.lower()
        return self._make(
            step,
            expectation,
            OUTCOME_VERIFIED if matched else OUTCOME_FAILED,
            started=started,
            reason="text_matches" if matched else "text_missing",
            message=(
                "The expected text is visible on screen."
                if matched
                else "The expected text is not visible on screen."
            ),
            method="ocr",
            evidence={"expected": needle, "observed": observed[:400]},
        )

    # ---------------------------------------------------------------- elements
    async def _verify_element_state(
        self,
        step: StepSpec,
        execution: ExecutionResult,
        started: float,
    ) -> VerificationResult:
        expectation = step.expect
        ref = execution.element_ref
        if ref is None or self.accessibility is None:
            return self._make(
                step,
                expectation,
                OUTCOME_UNCERTAIN,
                started=started,
                reason="missing_element_reference",
                message="The executed step carries no element to inspect.",
            )
        info, failure = await self._atspi(lambda: self.accessibility.element_info(ref))
        if failure is not None:
            return self._make(
                step,
                expectation,
                OUTCOME_UNCERTAIN,
                started=started,
                reason=f"atspi_{failure.status}",
                message=failure.message or "The element state could not be read.",
                evidence={"atspi": failure.to_dict()},
            )
        if not isinstance(info, dict) or info.get("status") != "success":
            payload = info if isinstance(info, dict) else {}
            return self._make(
                step,
                expectation,
                OUTCOME_FAILED,
                started=started,
                reason=str(payload.get("reason") or "element_unavailable"),
                message=str(
                    payload.get("message")
                    or "The element no longer exists, so its state cannot hold."
                ),
                method="accessibility",
            )

        states = (info.get("element") or {}).get("states") or {}
        wanted = (step.expect_text or "").strip().lower()
        evidence = {"states": states, "expected_state": wanted or None}
        if wanted:
            if wanted not in states:
                return self._make(
                    step,
                    expectation,
                    OUTCOME_UNCERTAIN,
                    started=started,
                    reason="unknown_state",
                    message=f"The element does not report state '{wanted}'.",
                    method="accessibility",
                    evidence=evidence,
                )
            held = bool(states.get(wanted))
        elif not states or ("enabled" not in states and "visible" not in states):
            # An empty (or unrelated) state map is not evidence that the element
            # is usable; only an explicitly reported state may be checked.
            return self._make(
                step,
                expectation,
                OUTCOME_UNCERTAIN,
                started=started,
                reason="no_state_data",
                message=(
                    "The element reports no usable state data (enabled/visible), so "
                    "its state cannot be verified."
                ),
                method="accessibility",
                evidence=evidence,
            )
        else:
            held = states.get("enabled") is not False and states.get("visible") is not False
        return self._make(
            step,
            expectation,
            OUTCOME_VERIFIED if held else OUTCOME_FAILED,
            started=started,
            reason="state_holds" if held else "state_missing",
            message=(
                f"The element state '{wanted}' holds."
                if held and wanted
                else (
                    "The element is present and enabled."
                    if held
                    else f"The element state '{wanted}' does not hold."
                    if wanted
                    else "The element is disabled or hidden."
                )
            ),
            method="accessibility",
            evidence=evidence,
        )

    async def _verify_element_gone(
        self,
        step: StepSpec,
        execution: ExecutionResult,
        started: float,
    ) -> VerificationResult:
        expectation = step.expect
        ref = execution.element_ref
        if ref is None or self.accessibility is None:
            return self._make(
                step,
                expectation,
                OUTCOME_UNCERTAIN,
                started=started,
                reason="missing_element_reference",
                message="The executed step carries no element to look for.",
            )
        info, failure = await self._atspi(lambda: self.accessibility.element_info(ref))
        if failure is not None:
            return self._make(
                step,
                expectation,
                OUTCOME_UNCERTAIN,
                started=started,
                reason=f"atspi_{failure.status}",
                message=failure.message or "The element could not be looked up.",
                evidence={"atspi": failure.to_dict()},
            )
        payload = info if isinstance(info, dict) else {}
        if payload.get("status") == "success":
            return self._make(
                step,
                expectation,
                OUTCOME_FAILED,
                started=started,
                reason="element_still_present",
                message="The element is still present.",
                method="accessibility",
            )
        reason = str(payload.get("reason") or "")
        if reason == "stale_element":
            return self._make(
                step,
                expectation,
                OUTCOME_VERIFIED,
                started=started,
                reason="element_gone",
                message="The element can no longer be resolved; it is gone.",
                method="accessibility",
            )
        return self._make(
            step,
            expectation,
            OUTCOME_UNCERTAIN,
            started=started,
            reason=reason or "lookup_failed",
            message=str(payload.get("message") or "The lookup was inconclusive."),
            method="accessibility",
        )

    # --------------------------------------------------------------- internals
    async def _atspi(self, factory: Any) -> Tuple[Optional[Any], Optional[AtspiOutcome]]:
        if self.guard is None:
            return await factory(), None
        outcome = await self.guard.run(factory)
        if outcome.ok:
            return outcome.value, None
        return None, outcome

    def _make(
        self,
        step: StepSpec,
        expectation: str,
        outcome: str,
        *,
        started: float,
        reason: str = "",
        message: str = "",
        method: str = "",
        evidence: Optional[Dict[str, Any]] = None,
    ) -> VerificationResult:
        return VerificationResult(
            step=step,
            expectation=expectation,
            outcome=outcome,
            reason=reason,
            message=message,
            method=method,
            evidence=evidence or {},
            duration_ms=(self._clock() - started) * 1000.0,
        )
