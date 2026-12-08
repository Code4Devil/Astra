"""Action execution for desktop objectives (Phase 4, M2).

The executor turns one planned :class:`~astra.computer_control.orchestrator.context.StepSpec`
into at most one dispatched action, through the Phase 1-3 implementations that
already exist:

* ``AccessibilityController`` for semantic actions (``invoke``, ``set_text``,
  ``focus``, ``get_text``),
* ``ScreenControlActuator`` for pointer and keyboard input,
* ``AppLauncherActuator`` for ``open_app``.

Two rules shape every path:

**Semantic.** The element is *re-resolved* with ``element_info`` immediately
before acting, and a ``stale_element`` answer rejects the step. Actionability
(actions present, enabled, editable where relevant) is re-checked on that fresh
information, never on the snapshot the selector used. ``AccessibilityController``
stays the only component that decides whether a reference is still valid.

**Visual.** Coordinates are only ever those ``VisualController.locate``
produced, and only after re-validation: the frame they came from must be fresh,
its window must still be the active window, and the point must fall inside the
monitor's logical geometry. If validation fails the executor re-localises
exactly once through the selector (vision only; switching strategies is M3
recovery) and re-validates. If that also fails the step is rejected — no
guessed coordinate is ever sent.

The executor never captures a screenshot and never verifies its own result:
success means "the actuator accepted the action", which is not step success.
Verification is :mod:`astra.computer_control.orchestrator.verification`.
"""

from __future__ import annotations

import asyncio
import dataclasses
import logging
from dataclasses import dataclass, field
from typing import Any, Dict, Optional, Tuple

from astra.computer_control.coordinates import MonitorGeometry
from astra.computer_control.orchestrator.atspi_guard import AtspiGuard, AtspiOutcome
from astra.computer_control.orchestrator.context import StepSpec, TaskExecutionContext
from astra.computer_control.orchestrator.selection import (
    STRATEGY_ACCESSIBILITY,
    STRATEGY_NONE,
    STRATEGY_VISION,
    SelectionResult,
    ToolSelector,
)

logger = logging.getLogger("astra.computer_control.orchestrator.execution")

STATUS_EXECUTED = "executed"
STATUS_REJECTED = "rejected"
STATUS_ERROR = "error"
STATUS_CANCELLED = "cancelled"

#: How old the frame behind a visual selection may be at actuation time.
DEFAULT_MAX_VISUAL_AGE_SECONDS = 1.5

DOUBLE_CLICK_VALUES = frozenset({"double", "double_click", "double-click", "dblclick"})
CLICK_BUTTONS = frozenset({"left", "right", "middle"})

#: Verbs that need a resolved target before anything can be dispatched.
SELECTION_VERBS = frozenset({"click", "set_text", "type_text", "focus"})

#: Verbs that use a target only to place focus or the pointer.
ANCHOR_VERBS = frozenset({"key", "scroll"})

#: Selection attempt reasons that are a *rejection of the target itself*, worth
#: surfacing instead of the generic "target_not_selected".
HARD_SELECTION_FAILURES = frozenset(
    {
        "stale_element",
        "not_actionable",
        "invalid_reference",
        "ambiguous_matches",
        "timeout",
        "busy",
        "saturated",
    }
)


@dataclass
class ExecutionResult:
    """Structured outcome of one execution attempt.

    ``dispatched`` says whether input was actually sent. ``ok`` says whether
    the actuator accepted it. Neither is proof the step achieved its goal; that
    is what verification decides.
    """

    step: StepSpec
    strategy: str = STRATEGY_NONE
    status: str = STATUS_REJECTED
    dispatched: bool = False
    ok: bool = False
    reason: str = ""
    message: str = ""
    detail: Dict[str, Any] = field(default_factory=dict)
    element_ref: Any = None
    frame_hash: str = ""
    monitor: Optional[str] = None
    selected_at: float = 0.0
    duration_ms: float = 0.0

    @property
    def executed(self) -> bool:
        return self.status == STATUS_EXECUTED

    @property
    def should_verify(self) -> bool:
        """Verification only makes sense after a dispatched, accepted action."""
        return bool(self.dispatched and self.ok)

    def to_dict(self) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "verb": self.step.verb,
            "target": self.step.target,
            "strategy": self.strategy,
            "status": self.status,
            "dispatched": self.dispatched,
            "ok": self.ok,
            "duration_ms": round(self.duration_ms, 1),
        }
        if self.reason:
            payload["reason"] = self.reason
        if self.message:
            payload["message"] = self.message
        if self.frame_hash:
            payload["frame_hash"] = self.frame_hash
        if self.monitor:
            payload["monitor"] = self.monitor
        if self.detail:
            payload["detail"] = dict(self.detail)
        return payload


class ActionExecutor:
    """Dispatches one resolved step through the existing control surfaces."""

    def __init__(
        self,
        accessibility: Optional[Any] = None,
        visual: Optional[Any] = None,
        actuator: Optional[Any] = None,
        ydotool_backend: Optional[Any] = None,
        app_launcher: Optional[Any] = None,
        hyprland: Optional[Any] = None,
        selector: Optional[ToolSelector] = None,
        guard: Optional[AtspiGuard] = None,
        max_visual_age: float = DEFAULT_MAX_VISUAL_AGE_SECONDS,
        clock: Any = None,
    ) -> None:
        self.accessibility = accessibility
        self.visual = visual
        self.actuator = actuator
        self.ydotool_backend = ydotool_backend
        self.app_launcher = app_launcher
        self.hyprland = hyprland
        self.selector = selector
        self.guard = guard
        self.max_visual_age = max(0.0, float(max_visual_age))
        import time as _time

        self._clock = clock or _time.time

    # ------------------------------------------------------------------ public
    async def execute(
        self,
        step: StepSpec,
        context: Optional[TaskExecutionContext] = None,
        selection: Optional[SelectionResult] = None,
    ) -> ExecutionResult:
        """Executes ``step`` and reports what was dispatched (not success)."""
        started = self._clock()

        if context is not None and context.is_stopped:
            return self._result(
                step,
                STATUS_CANCELLED,
                STRATEGY_NONE,
                started=started,
                reason="task_stopped",
                message=(
                    f"Task '{context.cancel_reason}' is no longer active; nothing was sent."
                    if context.is_cancelled
                    else "The task deadline passed; nothing was sent."
                ),
            )

        verb = step.verb
        try:
            if verb == "wait":
                return await self._wait(step, started)
            if verb == "open_app":
                return await self._open_app(step, started)
            if verb == "key" and not (step.target or "").strip():
                return await self._dispatch_keys(step, None, started)
            if verb == "scroll" and not (step.target or "").strip():
                return await self._dispatch_scroll(step, None, started)

            if selection is None:
                selection = await self._selector().select(
                    step, window=step.window or None
                )
            strategy = selection.strategy or STRATEGY_NONE

            if context is not None and context.is_stopped:
                return self._result(
                    step,
                    STATUS_CANCELLED,
                    strategy,
                    started=started,
                    reason="task_stopped",
                    message="The task stopped while the target was being resolved.",
                )

            if not selection.selected:
                reason = self._selection_reason(selection)
                return self._result(
                    step,
                    STATUS_REJECTED,
                    strategy,
                    started=started,
                    reason=reason,
                    message=selection.message
                    or "No safe target was resolved; nothing was sent.",
                    detail={"attempts": list(selection.attempts)},
                )

            if strategy == STRATEGY_ACCESSIBILITY:
                return await self._execute_semantic(step, selection, context, started)
            if strategy == STRATEGY_VISION:
                return await self._execute_visual(step, selection, context, started)

            return self._result(
                step,
                STATUS_REJECTED,
                strategy,
                started=started,
                reason="unsupported_strategy",
                message=f"Selection strategy '{strategy}' cannot be executed.",
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("execution_error verb=%s error=%s", step.verb, exc)
            return self._result(
                step,
                STATUS_ERROR,
                STRATEGY_NONE,
                started=started,
                reason="execution_error",
                message=str(exc),
            )

    # ----------------------------------------------------------------- helpers
    @staticmethod
    def _selection_reason(selection: SelectionResult) -> str:
        """Names why nothing was selected, preferring a concrete rejection."""
        if selection.requires_clarification:
            return "clarification_required"
        for attempt in reversed(selection.attempts):
            reason = str(attempt.get("reason") or "")
            if reason in HARD_SELECTION_FAILURES:
                return reason
        return "target_not_selected"

    def _selector(self) -> ToolSelector:
        if self.selector is None:
            self.selector = ToolSelector(
                accessibility=self.accessibility,
                visual=self.visual,
                guard=self.guard,
            )
        return self.selector

    async def _atspi(self, factory: Any) -> Tuple[Optional[Any], Optional[AtspiOutcome]]:
        """Runs an accessibility call through the guard when one is configured."""
        if self.guard is None:
            return await factory(), None
        outcome = await self.guard.run(factory)
        if outcome.ok:
            return outcome.value, None
        return None, outcome

    def _guard_failure(
        self,
        step: StepSpec,
        strategy: str,
        started: float,
        outcome: AtspiOutcome,
    ) -> ExecutionResult:
        return self._result(
            step,
            STATUS_ERROR,
            strategy,
            started=started,
            reason=f"atspi_{outcome.status}",
            message=outcome.message or "The accessibility call did not complete.",
            detail={"atspi": outcome.to_dict(), "retryable": outcome.transient},
        )

    def _result(
        self,
        step: StepSpec,
        status: str,
        strategy: str,
        *,
        started: float,
        reason: str = "",
        message: str = "",
        detail: Optional[Dict[str, Any]] = None,
        dispatched: bool = False,
        ok: bool = False,
        element_ref: Any = None,
        frame_hash: str = "",
        monitor: Optional[str] = None,
        selected_at: float = 0.0,
    ) -> ExecutionResult:
        return ExecutionResult(
            step=step,
            strategy=strategy,
            status=status,
            dispatched=dispatched,
            ok=ok,
            reason=reason,
            message=message,
            detail=detail or {},
            element_ref=element_ref,
            frame_hash=frame_hash,
            monitor=monitor,
            selected_at=selected_at,
            duration_ms=(self._clock() - started) * 1000.0,
        )

    def _actuator_failure(
        self,
        step: StepSpec,
        strategy: str,
        started: float,
        payload: Dict[str, Any],
        detail: Optional[Dict[str, Any]] = None,
        element_ref: Any = None,
        frame_hash: str = "",
        monitor: Optional[str] = None,
    ) -> ExecutionResult:
        return self._result(
            step,
            STATUS_ERROR,
            strategy,
            started=started,
            reason=str(payload.get("reason") or "actuator_error"),
            message=str(payload.get("message") or "The control surface rejected the action."),
            detail={**(detail or {}), "actuator": payload},
            dispatched=True,
            ok=False,
            element_ref=element_ref,
            frame_hash=frame_hash,
            monitor=monitor,
        )

    def _accepted(
        self,
        step: StepSpec,
        strategy: str,
        started: float,
        payload: Dict[str, Any],
        detail: Optional[Dict[str, Any]] = None,
        element_ref: Any = None,
        frame_hash: str = "",
        monitor: Optional[str] = None,
        selected_at: float = 0.0,
    ) -> ExecutionResult:
        merged = dict(detail or {})
        merged.setdefault("actuator", payload)
        return self._result(
            step,
            STATUS_EXECUTED,
            strategy,
            started=started,
            reason="dispatched",
            message=str(payload.get("message") or payload.get("summary") or "Action dispatched."),
            detail=merged,
            dispatched=True,
            ok=True,
            element_ref=element_ref,
            frame_hash=frame_hash,
            monitor=monitor,
            selected_at=selected_at,
        )

    async def _window_before(self, step: StepSpec) -> Optional[Dict[str, Any]]:
        """Baseline for ``expect="window_changed"`` (a query, not a capture)."""
        if step.expect != "window_changed" or self.hyprland is None:
            return None
        try:
            return await self.hyprland.get_active_window()
        except Exception:
            return None

    # ------------------------------------------------------------ target-free
    async def _wait(self, step: StepSpec, started: float) -> ExecutionResult:
        seconds = self._wait_seconds(step)
        await asyncio.sleep(seconds)
        return self._result(
            step,
            STATUS_EXECUTED,
            STRATEGY_NONE,
            started=started,
            reason="waited",
            message=f"Waited {seconds:.2f}s.",
            detail={"waited_seconds": round(seconds, 3)},
            dispatched=True,
            ok=True,
        )

    @staticmethod
    def _wait_seconds(step: StepSpec) -> float:
        if step.amount is not None:
            try:
                return max(0.0, min(60.0, float(step.amount)))
            except (TypeError, ValueError):
                pass
        try:
            return max(0.0, min(60.0, float(step.value)))
        except (TypeError, ValueError):
            return 1.0

    async def _open_app(self, step: StepSpec, started: float) -> ExecutionResult:
        name = (step.app or step.target or step.value or "").strip()
        if not name:
            return self._result(
                step,
                STATUS_REJECTED,
                STRATEGY_NONE,
                started=started,
                reason="missing_app",
                message="open_app needs an application name (app or target).",
            )
        if self.app_launcher is None:
            return self._result(
                step,
                STATUS_ERROR,
                STRATEGY_NONE,
                started=started,
                reason="launcher_unavailable",
                message="No application launcher is configured.",
            )
        # Baseline first: a launch changes the active window, and the verifier
        # can only detect that change against a pre-dispatch snapshot.
        window_before = await self._window_before(step)
        payload = await self.app_launcher.execute(
            "app_launch", {"app_name": name, "args": step.value}
        )
        if payload.get("status") != "success":
            return self._actuator_failure(
                step, STRATEGY_NONE, started, payload, detail={"window_before": window_before}
            )
        return self._accepted(
            step,
            STRATEGY_NONE,
            started,
            payload,
            detail={"app_name": name, "window_before": window_before},
        )

    async def _dispatch_keys(
        self,
        step: StepSpec,
        element_ref: Any,
        started: float,
        strategy: str = STRATEGY_NONE,
    ) -> ExecutionResult:
        combo = (step.value or "").strip()
        if not combo:
            return self._result(
                step,
                STATUS_REJECTED,
                strategy,
                started=started,
                reason="missing_shortcut",
                message="The key step needs a shortcut in 'value' (for example 'ctrl+s').",
            )
        if self.actuator is None and self.ydotool_backend is None:
            return self._result(
                step,
                STATUS_ERROR,
                strategy,
                started=started,
                reason="input_unavailable",
                message="No screen-control actuator or ydotool backend is configured.",
            )
        repeat = 1
        if step.amount is not None:
            try:
                repeat = max(1, min(20, int(step.amount)))
            except (TypeError, ValueError):
                repeat = 1
        window_before = await self._window_before(step)
        # Route a single, non-combined key through the safe ydotool backend so
        # its held-input tracking and release guarantees apply. Combined
        # shortcuts (ctrl+s, ...) keep using wtype, which handles modifiers as
        # one atomic transaction.
        backend_press = None
        if self.ydotool_backend is not None and "+" not in combo:
            for name in ("press_key", "press", "key"):
                candidate = getattr(self.ydotool_backend, name, None)
                if callable(candidate):
                    backend_press = candidate
                    break
        if backend_press is not None:
            payload = {"status": "error", "message": "backend has no press method"}
            for _ in range(max(1, repeat)):
                one = await backend_press(combo)
                if not isinstance(one, dict) or one.get("status") != "success":
                    payload = one if isinstance(one, dict) else {"status": "error", "message": str(one)}
                    break
                payload = one
            if not isinstance(payload, dict) or payload.get("status") != "success":
                payload = payload if isinstance(payload, dict) else {"status": "error", "message": str(payload)}
        elif self.actuator is not None:
            payload = await self.actuator.send_keys(combo, repeat=repeat)
        else:
            payload = {"status": "error", "message": "No input backend is configured."}
        detail = {"keys": combo, "repeat": repeat, "window_before": window_before, "backend": "ydotool" if (self.ydotool_backend is not None and "+" not in combo) else "actuator"}
        if payload.get("status") != "success":
            return self._actuator_failure(
                step, strategy, started, payload, detail=detail, element_ref=element_ref
            )
        return self._accepted(
            step, strategy, started, payload, detail=detail, element_ref=element_ref
        )

    async def _dispatch_scroll(
        self,
        step: StepSpec,
        target: Optional[Dict[str, Any]],
        started: float,
        strategy: str = STRATEGY_NONE,
        detail: Optional[Dict[str, Any]] = None,
        element_ref: Any = None,
    ) -> ExecutionResult:
        direction = (step.value or "down").strip().lower()
        amount = 3
        if step.amount is not None:
            try:
                amount = max(1, min(50, int(step.amount)))
            except (TypeError, ValueError):
                amount = 3
        if self.actuator is None and self.ydotool_backend is None:
            return self._result(
                step,
                STATUS_ERROR,
                strategy,
                started=started,
                reason="input_unavailable",
                message="No screen-control actuator or ydotool backend is configured.",
            )
        window_before = await self._window_before(step)
        if target and hasattr(self.actuator, "move_cursor"):
            await self.actuator.move_cursor(int(target["x"]), int(target["y"]))
        if self.ydotool_backend is not None and callable(getattr(self.ydotool_backend, "scroll", None)):
            payload = await self.ydotool_backend.scroll(direction, amount=amount)
        else:
            payload = await self.actuator.scroll(direction, amount=amount)
        merged = {**(detail or {}), "direction": direction, "amount": amount,
                  "window_before": window_before}
        if payload.get("status") != "success":
            return self._actuator_failure(
                step,
                strategy,
                started,
                payload,
                detail=merged,
                element_ref=element_ref,
                frame_hash=(target or {}).get("frame_hash", ""),
                monitor=(target or {}).get("monitor"),
            )
        return self._accepted(
            step,
            strategy,
            started,
            payload,
            detail=merged,
            element_ref=element_ref,
            frame_hash=(target or {}).get("frame_hash", ""),
            monitor=(target or {}).get("monitor"),
        )

    # ---------------------------------------------------------------- semantic
    async def _execute_semantic(
        self,
        step: StepSpec,
        selection: SelectionResult,
        context: Optional[TaskExecutionContext],
        started: float,
    ) -> ExecutionResult:
        strategy = STRATEGY_ACCESSIBILITY
        ref = selection.element_ref
        if ref is None or self.accessibility is None:
            return self._result(
                step,
                STATUS_ERROR,
                strategy,
                started=started,
                reason="controller_unavailable",
                message="The accessibility controller is not available.",
            )
        if step.verb in ("set_text", "type_text") and step.value is None:
            return self._result(
                step,
                STATUS_REJECTED,
                strategy,
                started=started,
                reason="missing_value",
                message=f"{step.verb} needs text in 'value'.",
            )

        # Re-resolve immediately before acting: the selector's snapshot may
        # already be out of date, and only the controller may judge staleness.
        info, failure = await self._atspi(lambda: self.accessibility.element_info(ref))
        if failure is not None:
            return self._guard_failure(step, strategy, started, failure)
        if not isinstance(info, dict) or info.get("status") != "success":
            payload = info if isinstance(info, dict) else {}
            reason = str(payload.get("reason") or "element_unavailable")
            status = STATUS_REJECTED if reason in ("stale_element", "unavailable") else STATUS_ERROR
            return self._result(
                step,
                status,
                strategy,
                started=started,
                reason=reason,
                message=str(payload.get("message") or "The element could not be re-resolved."),
                detail={"retryable": reason == "unavailable"},
            )

        element = info.get("element") or {}
        problem = self._actionability_problem(step, element)
        if problem is not None:
            return self._result(
                step,
                STATUS_REJECTED,
                strategy,
                started=started,
                reason="not_actionable",
                message=problem,
                element_ref=ref,
            )

        if context is not None and context.is_stopped:
            return self._result(
                step,
                STATUS_CANCELLED,
                strategy,
                started=started,
                reason="task_stopped",
                message="The task stopped before the action was sent.",
                element_ref=ref,
            )

        verb = step.verb
        detail: Dict[str, Any] = {
            "role": element.get("role"),
            "name": element.get("name"),
            "actions": list(element.get("actions") or []),
            "path": list(element.get("path") or []),
            "window_before": await self._window_before(step),
        }

        if verb == "click":
            payload, failure = await self._atspi(lambda: self.accessibility.invoke(ref))
            if failure is not None:
                return self._guard_failure(step, strategy, started, failure)
        elif verb == "set_text":
            payload, failure = await self._atspi(
                lambda: self.accessibility.set_text(ref, step.value or "")
            )
            if failure is not None:
                return self._guard_failure(step, strategy, started, failure)
        elif verb == "type_text":
            focused, focus_failure = await self._atspi(lambda: self.accessibility.focus(ref))
            if focus_failure is not None:
                return self._guard_failure(step, strategy, started, focus_failure)
            if not isinstance(focused, dict) or focused.get("status") != "success":
                return self._result(
                    step,
                    STATUS_REJECTED,
                    strategy,
                    started=started,
                    reason=str((focused or {}).get("reason") or "focus_failed"),
                    message=str((focused or {}).get("message") or "The element refused focus."),
                    element_ref=ref,
                )
            if self.actuator is None:
                return self._result(
                    step,
                    STATUS_ERROR,
                    strategy,
                    started=started,
                    reason="input_unavailable",
                    message="No screen-control actuator is configured for typing.",
                    element_ref=ref,
                )
            if self.actuator is not None:
                payload = await self.actuator.type_text(step.value or "")
            else:
                payload = await self.ydotool_backend.type_text(step.value or "")
        elif verb == "focus":
            payload, failure = await self._atspi(lambda: self.accessibility.focus(ref))
            if failure is not None:
                return self._guard_failure(step, strategy, started, failure)
        elif verb == "key":
            focused, focus_failure = await self._atspi(lambda: self.accessibility.focus(ref))
            if focus_failure is not None:
                return self._guard_failure(step, strategy, started, focus_failure)
            if not isinstance(focused, dict) or focused.get("status") != "success":
                return self._result(
                    step,
                    STATUS_REJECTED,
                    strategy,
                    started=started,
                    reason=str((focused or {}).get("reason") or "focus_failed"),
                    message=str((focused or {}).get("message") or "The element refused focus."),
                    element_ref=ref,
                )
            return await self._dispatch_keys(step, ref, started, strategy=strategy)
        elif verb == "scroll":
            focused, focus_failure = await self._atspi(lambda: self.accessibility.focus(ref))
            if focus_failure is not None:
                return self._guard_failure(step, strategy, started, focus_failure)
            return await self._dispatch_scroll(
                step, None, started, strategy=strategy, detail=detail, element_ref=ref
            )
        else:  # pragma: no cover - STEP_VERBS is closed
            return self._result(
                step,
                STATUS_REJECTED,
                strategy,
                started=started,
                reason="unsupported_verb",
                message=f"Verb '{verb}' has no semantic path.",
            )

        if not isinstance(payload, dict):
            return self._result(
                step,
                STATUS_ERROR,
                strategy,
                started=started,
                reason="invalid_response",
                message="The accessibility controller returned no result.",
            )
        if payload.get("status") != "success":
            return self._actuator_failure(
                step, strategy, started, payload, detail=detail, element_ref=ref
            )
        return self._accepted(
            step, strategy, started, payload, detail=detail, element_ref=ref
        )

    def _actionability_problem(self, step: StepSpec, element: Dict[str, Any]) -> Optional[str]:
        states = element.get("states") or {}
        if states.get("enabled") is False:
            return "The element is disabled."
        if states.get("visible") is False:
            return "The element is not visible."
        if step.verb == "click":
            if "actions" in element and not list(element.get("actions") or []):
                return "The element exposes no accessible actions."
        if step.verb in ("set_text", "type_text"):
            if states.get("editable") is False:
                return "The element is not an editable text field."
        return None

    # ------------------------------------------------------------------ visual
    async def _execute_visual(
        self,
        step: StepSpec,
        selection: SelectionResult,
        context: Optional[TaskExecutionContext],
        started: float,
    ) -> ExecutionResult:
        strategy = STRATEGY_VISION
        problem = await self._visual_problem(selection, step, context)
        relocalised = False
        if problem is not None:
            reason, message = problem
            attempts = list(selection.attempts)
            replacement = await self._relocalise(step)
            if replacement is None:
                return self._result(
                    step,
                    STATUS_REJECTED,
                    strategy,
                    started=started,
                    reason=reason,
                    message=(
                        f"{message} Re-localisation did not produce a usable target, "
                        "so nothing was sent."
                    ),
                    detail={"attempts": attempts, "relocalised": False},
                )
            selection = replacement
            relocalised = True
            problem = await self._visual_problem(selection, step, context)
            if problem is not None:
                reason, message = problem
                return self._result(
                    step,
                    STATUS_REJECTED,
                    strategy,
                    started=started,
                    reason=reason,
                    message=f"{message} The re-localised target was rejected too; nothing was sent.",
                    detail={"attempts": attempts + list(selection.attempts), "relocalised": True},
                )

        visual = selection.visual or {}
        best = visual.get("best") or {}
        frame = visual.get("frame") or {}
        monitor_summary = visual.get("monitor") or {}
        target = dict(best.get("desktop") or {})
        frame_hash = str(frame.get("frame_hash") or selection.frame_hash)
        monitor_name = str(monitor_summary.get("name") or "")
        detail: Dict[str, Any] = {
            "confidence": best.get("confidence"),
            "description": best.get("description"),
            "bbox": best.get("bbox"),
            "frame_age_seconds": frame.get("age_seconds"),
            "window_class": frame.get("window_class"),
            "window_title": frame.get("window_title"),
            "relocalised": relocalised,
            "window_before": await self._window_before(step),
        }

        if context is not None and context.is_stopped:
            return self._result(
                step,
                STATUS_CANCELLED,
                strategy,
                started=started,
                reason="task_stopped",
                message="The task stopped before the click was sent.",
                frame_hash=frame_hash,
                monitor=monitor_name,
                selected_at=selection.selected_at,
            )

        if self.actuator is None and self.ydotool_backend is None:
            return self._result(
                step,
                STATUS_ERROR,
                strategy,
                started=started,
                reason="input_unavailable",
                message="No screen-control actuator or ydotool backend is configured.",
            )

        if step.verb == "click":
            button, double = self._click_shape(step)
            if self.ydotool_backend is not None:
                click_fn = getattr(self.ydotool_backend, "click", None)
                if callable(click_fn):
                    payload = await click_fn(
                        button=button, x=int(target["x"]), y=int(target["y"]), double=double
                    )
                else:
                    payload = await self.actuator.click(
                        x=int(target["x"]), y=int(target["y"]), button=button, double=double
                    )
            else:
                payload = await self.actuator.click(
                    x=int(target["x"]), y=int(target["y"]), button=button, double=double
                )
        elif step.verb == "focus":
            if self.ydotool_backend is not None and callable(getattr(self.ydotool_backend, "click", None)):
                payload = await self.ydotool_backend.click(
                    button="left", x=int(target["x"]), y=int(target["y"]), double=False
                )
            else:
                payload = await self.actuator.click(
                    x=int(target["x"]), y=int(target["y"]), button="left", double=False
                )
        elif step.verb == "type_text":
            if step.value is None:
                return self._result(
                    step,
                    STATUS_REJECTED,
                    strategy,
                    started=started,
                    reason="missing_value",
                    message="type_text needs text in 'value'.",
                )
            if self.ydotool_backend is not None and callable(getattr(self.ydotool_backend, "click", None)):
                clicked = await self.ydotool_backend.click(
                    button="left", x=int(target["x"]), y=int(target["y"]), double=False
                )
            else:
                clicked = await self.actuator.click(
                    x=int(target["x"]), y=int(target["y"]), button="left", double=False
                )
            if clicked.get("status") != "success":
                return self._actuator_failure(
                    step, strategy, started, clicked, detail=detail,
                    frame_hash=frame_hash, monitor=monitor_name,
                )
            if self.actuator is not None:
                payload = await self.actuator.type_text(step.value or "")
            else:
                payload = await self.ydotool_backend.type_text(step.value or "")
        elif step.verb == "set_text":
            if step.value is None:
                return self._result(
                    step,
                    STATUS_REJECTED,
                    strategy,
                    started=started,
                    reason="missing_value",
                    message="set_text needs text in 'value'.",
                )
            # Visual replacement: click the field, select all, type over it.
            if self.ydotool_backend is not None and callable(getattr(self.ydotool_backend, "click", None)):
                clicked = await self.ydotool_backend.click(
                    button="left", x=int(target["x"]), y=int(target["y"]), double=False
                )
            else:
                clicked = await self.actuator.click(
                    x=int(target["x"]), y=int(target["y"]), button="left", double=False
                )
            if clicked.get("status") != "success":
                return self._actuator_failure(
                    step, strategy, started, clicked, detail=detail,
                    frame_hash=frame_hash, monitor=monitor_name,
                )
            selected_all = await self.actuator.send_keys("ctrl+a")
            if selected_all.get("status") != "success":
                return self._actuator_failure(
                    step, strategy, started, selected_all, detail=detail,
                    frame_hash=frame_hash, monitor=monitor_name,
                )
            if self.actuator is not None:
                payload = await self.actuator.type_text(step.value or "")
            else:
                payload = await self.ydotool_backend.type_text(step.value or "")
        elif step.verb == "key":
            if self.actuator is not None and hasattr(self.actuator, "move_cursor"):
                await self.actuator.move_cursor(int(target["x"]), int(target["y"]))
            return await self._dispatch_keys(step, None, started, strategy=strategy)
        elif step.verb == "scroll":
            return await self._dispatch_scroll(
                step,
                {**target, "frame_hash": frame_hash, "monitor": monitor_name},
                started,
                strategy=strategy,
                detail=detail,
            )
        else:  # pragma: no cover - STEP_VERBS is closed
            return self._result(
                step,
                STATUS_REJECTED,
                strategy,
                started=started,
                reason="unsupported_verb",
                message=f"Verb '{step.verb}' has no visual path.",
            )

        if not isinstance(payload, dict) or payload.get("status") != "success":
            return self._actuator_failure(
                step,
                strategy,
                started,
                payload if isinstance(payload, dict) else {},
                detail=detail,
                frame_hash=frame_hash,
                monitor=monitor_name,
            )
        return self._accepted(
            step,
            strategy,
            started,
            payload,
            detail=detail,
            frame_hash=frame_hash,
            monitor=monitor_name,
            selected_at=selection.selected_at,
        )

    async def _relocalise(self, step: StepSpec) -> Optional[SelectionResult]:
        """One vision-only re-localisation attempt (strategy switching is M3)."""
        vision_step = dataclasses.replace(step, allow_semantic=False)
        try:
            candidate = await self._selector().select(vision_step, window=step.window or None)
        except Exception as exc:  # pragma: no cover - controller-specific
            logger.warning("relocalise_error error=%s", exc)
            return None
        if candidate.status != "selected" or candidate.strategy != STRATEGY_VISION:
            return None
        return candidate

    @staticmethod
    def _click_shape(step: StepSpec) -> Tuple[str, bool]:
        value = (step.value or "").strip().lower()
        button = "left"
        double = False
        for token in value.replace(",", " ").split():
            if token in DOUBLE_CLICK_VALUES:
                double = True
            elif token in CLICK_BUTTONS:
                button = token
        return button, double

    async def _visual_problem(
        self,
        selection: SelectionResult,
        step: StepSpec,
        context: Optional[TaskExecutionContext],
    ) -> Optional[Tuple[str, str]]:
        """Validates visual selection evidence before any coordinate is used."""
        visual = selection.visual or {}
        best = visual.get("best") or {}
        frame = visual.get("frame") or {}
        monitor_payload = visual.get("monitor") or {}

        if not best or not best.get("desktop"):
            return (
                "invalid_selection",
                "The visual selection carries no validated desktop coordinate.",
            )

        frame_hash = str(frame.get("frame_hash") or "")
        if not frame_hash:
            return (
                "invalid_selection",
                "The visual selection carries no frame hash, so it cannot be proven current.",
            )
        if context is not None and context.frame_hash and context.frame_hash != frame_hash:
            return (
                "stale_selection",
                "The selection refers to a frame this task no longer observes.",
            )

        age = self._frame_age(frame, selection)
        if age is None:
            return (
                "unverifiable_selection",
                "The selection carries no frame timestamp, so its freshness is unknown.",
            )
        if age > self.max_visual_age:
            return (
                "stale_selection",
                f"The screenshot behind the target is {age:.2f}s old "
                f"(limit {self.max_visual_age:.2f}s).",
            )

        try:
            monitor = MonitorGeometry.from_dict(monitor_payload)
        except (TypeError, ValueError) as exc:
            return ("invalid_monitor", f"Monitor geometry is unreadable: {exc}")
        if not monitor.name or monitor.width <= 0 or monitor.height <= 0:
            return ("invalid_monitor", "The selection has no usable monitor geometry.")

        desktop = best.get("desktop") or {}
        try:
            x = float(desktop["x"])
            y = float(desktop["y"])
        except (KeyError, TypeError, ValueError):
            return ("invalid_selection", "The desktop coordinate is not numeric.")
        if not monitor.contains(x, y):
            return (
                "outside_monitor",
                f"({x:.0f}, {y:.0f}) is outside monitor '{monitor.name}'.",
            )

        if self.hyprland is None:
            return (
                "unverifiable_selection",
                "No window service is available to confirm which window is active.",
            )
        try:
            active = await self.hyprland.get_active_window()
        except Exception as exc:
            return ("window_unavailable", f"Could not read the active window: {exc}")
        if not active:
            return ("window_unavailable", "There is no active window to act in.")

        frame_class = str(frame.get("window_class") or "").strip().lower()
        frame_title = str(frame.get("window_title") or "").strip().lower()
        active_class = str(active.get("class") or "").strip().lower()
        active_title = str(active.get("title") or "").strip().lower()
        if frame_class and active_class and frame_class != active_class:
            return (
                "window_changed",
                f"The screenshot was taken in '{frame_class}' but '{active_class}' is active now.",
            )
        if frame_title and active_title and frame_title != active_title:
            return (
                "window_changed",
                "The window title changed since the screenshot was taken.",
            )
        if step.window:
            needle = step.window.strip().lower()
            haystack = f"{active_class} {active_title}"
            if needle not in haystack:
                return (
                    "window_changed",
                    f"The active window is '{active.get('title') or active_class}', "
                    f"not '{step.window}'.",
                )
        return None

    def _frame_age(self, frame: Dict[str, Any], selection: SelectionResult) -> Optional[float]:
        timestamp = frame.get("timestamp")
        if isinstance(timestamp, (int, float)) and timestamp > 0:
            return max(0.0, self._clock() - float(timestamp))
        age = frame.get("age_seconds")
        if isinstance(age, (int, float)):
            # ``age_seconds`` was measured when the selection was produced.
            return max(0.0, float(age) + max(0.0, self._clock() - selection.selected_at))
        return None
