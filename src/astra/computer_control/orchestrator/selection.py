"""
Tool selection for desktop objectives (Phase 4, M1).

Policy, in order:

1. **AT-SPI** when the target is semantically identifiable, actionable and
   unambiguous. Matches are re-resolved through ``AccessibilityController``
   (which preserves ``ElementRef`` staleness checks) before being accepted.
2. **Visual localisation** when semantic access is unavailable, ambiguous or
   stale. Only a candidate the controller already validated (``best`` present
   and ``requires_clarification`` false) is accepted.
3. **Clarification** when neither strategy can justify an action. Nothing is
   clicked on a guess.

This module produces *selection evidence only*: it never captures a screenshot,
moves the pointer or types. Coordinates that appear in the result come from
``VisualController.locate`` and stay paired with their ``frame_hash`` so a later
executor can reject stale ones.

Known limitation (by design, documented rather than papered over)
------------------------------------------------------------------
AT-SPI calls run on worker threads inside ``AccessibilityController``
(``asyncio.to_thread``). ``asyncio.wait_for`` around such a call only stops
*this coroutine from waiting*; it does not abort the blocked pyatspi/D-Bus
thread, and Python has no supported way to cancel a running thread. The
``atspi_timeout`` below is therefore an **advisory** deadline: on expiry the
selector records ``reason="timeout"`` and moves on, while the orphaned worker
finishes (or never does) in the background. Hard cancellation of AT-SPI is not
provided, and nothing in this module claims otherwise.

M2 adds an optional :class:`~astra.computer_control.orchestrator.atspi_guard.AtspiGuard`.
When one is supplied every accessibility round trip goes through it, which
bounds how many calls may be in flight, refuses to queue behind a wedged bus
(``reason="busy"``) and short-circuits a repeatedly failing one
(``reason="unavailable"``). The guard changes admission and bookkeeping, never
the advisory nature of the deadline.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from astra.computer_control.models import ElementRef
from astra.computer_control.orchestrator.atspi_guard import AtspiGuard
from astra.computer_control.orchestrator.context import StepSpec

logger = logging.getLogger("astra.computer_control.orchestrator.selection")

STRATEGY_ACCESSIBILITY = "accessibility"
STRATEGY_VISION = "vision"
STRATEGY_NONE = "none"

STATUS_SELECTED = "selected"
STATUS_NEEDS_CLARIFICATION = "needs_clarification"
STATUS_NOT_FOUND = "not_found"

#: Default advisory deadline for one AT-SPI round trip (see module docstring).
DEFAULT_ATSPI_TIMEOUT_SECONDS = 5.0


class AtspiCallError(RuntimeError):
    """A guarded accessibility call did not produce a value.

    ``reason`` is one of ``timeout``, ``busy``, ``unavailable`` or ``error`` and
    is reported verbatim in the selection attempts so callers can tell a slow
    bus from a saturated or circuit-broken one.
    """

    def __init__(self, reason: str, message: str = "") -> None:
        super().__init__(message or reason)
        self.reason = reason


def _summarise_element(element: Dict[str, Any]) -> Dict[str, Any]:
    """Trims an AT-SPI element record to the fields needed as evidence."""
    return {
        "app": element.get("app"),
        "role": element.get("role"),
        "name": element.get("name"),
        "description": element.get("description"),
        "actions": list(element.get("actions") or []),
        "states": dict(element.get("states") or {}),
        "path": list(element.get("path") or []),
    }


def _summarise_visual(located: Dict[str, Any]) -> Dict[str, Any]:
    """Trims a ``VisualController.locate`` result, keeping its freshness proof."""
    best = located.get("best") or {}
    frame = located.get("frame") or {}
    return {
        "instruction": located.get("instruction"),
        "monitor": (located.get("monitor") or {}).get("name"),
        "best": {
            "description": best.get("description"),
            "confidence": best.get("confidence"),
            # Produced by the vision layer at selection time, not by a planner.
            "desktop": best.get("desktop"),
            "bbox": best.get("bbox"),
        },
        "frame": {
            "frame_hash": frame.get("frame_hash"),
            "age_seconds": frame.get("age_seconds"),
            "window_class": frame.get("window_class"),
            "window_title": frame.get("window_title"),
        },
        "threshold": located.get("threshold"),
        "rejected": list(located.get("rejected") or []),
    }


@dataclass
class SelectionResult:
    """Outcome of resolving one planned step to a place to act."""

    step: StepSpec
    strategy: str = STRATEGY_NONE
    status: str = STATUS_NOT_FOUND
    element_ref: Optional[ElementRef] = None
    element: Optional[Dict[str, Any]] = None
    visual: Optional[Dict[str, Any]] = None
    attempts: List[Dict[str, Any]] = field(default_factory=list)
    message: str = ""
    #: When the target was resolved (wall clock). Visual freshness is measured
    #: from the frame's own timestamp, with this as the fallback anchor.
    selected_at: float = 0.0

    @property
    def selected(self) -> bool:
        """True only when a strategy produced something safe to act on."""
        if self.status != STATUS_SELECTED:
            return False
        return self.element_ref is not None or self.visual is not None

    @property
    def requires_clarification(self) -> bool:
        return self.status == STATUS_NEEDS_CLARIFICATION

    @property
    def frame_hash(self) -> str:
        """Frame the visual choice was grounded in (empty for semantic picks)."""
        frame = (self.visual or {}).get("frame") or {}
        return str(frame.get("frame_hash") or "")

    def to_dict(self) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "status": self.status,
            "strategy": self.strategy,
            "step": self.step.to_dict(),
            "attempts": list(self.attempts),
        }
        if self.element_ref is not None:
            payload["element_ref"] = self.element_ref.to_dict()
        if self.element is not None:
            payload["element"] = _summarise_element(self.element)
        if self.visual is not None:
            payload["visual"] = _summarise_visual(self.visual)
        if self.message:
            payload["message"] = self.message
        return payload


class ToolSelector:
    """Resolves a ``StepSpec`` to a semantic element or a validated visual target."""

    def __init__(
        self,
        accessibility: Optional[Any] = None,
        visual: Optional[Any] = None,
        atspi_timeout: Optional[float] = DEFAULT_ATSPI_TIMEOUT_SECONDS,
        guard: Optional[AtspiGuard] = None,
        clock: Any = None,
    ) -> None:
        self.accessibility = accessibility
        self.visual = visual
        self.atspi_timeout = atspi_timeout
        self.guard = guard
        import time as _time

        self._clock = clock or _time.time

    def guard_status(self) -> Optional[Dict[str, Any]]:
        """Admission/breaker state when a guard is configured."""
        return self.guard.snapshot() if self.guard is not None else None

    # ------------------------------------------------------------------ public
    async def select(
        self,
        step: StepSpec,
        app: Optional[str] = None,
        window: Optional[str] = None,
    ) -> SelectionResult:
        """Selects the target for ``step``, preferring AT-SPI over vision."""
        result = SelectionResult(step=step)

        semantic = await self._select_semantic(step, app, window, result.attempts)
        if semantic is not None:
            result.strategy = STRATEGY_ACCESSIBILITY
            result.status = STATUS_SELECTED
            result.element_ref = semantic["ref"]
            result.element = semantic["element"]
            result.selected_at = self._clock()
            name = semantic["element"].get("name") or step.target
            result.message = f"Selected '{name}' through the accessibility tree."
            return result

        visual_state, visual_payload = await self._select_visual(step, window, result.attempts)
        if visual_state == "selected" and isinstance(visual_payload, dict):
            best = visual_payload.get("best") or {}
            result.strategy = STRATEGY_VISION
            result.status = STATUS_SELECTED
            result.visual = visual_payload
            result.selected_at = self._clock()
            result.message = (
                f"Selected '{best.get('description')}' visually "
                f"(confidence {best.get('confidence')})."
            )
            return result

        ambiguous = visual_state == "clarify" or any(
            attempt.get("reason") == "ambiguous_matches" for attempt in result.attempts
        )
        if ambiguous:
            result.status = STATUS_NEEDS_CLARIFICATION
            result.message = (
                "The target is ambiguous or below the confidence threshold; "
                "refine the target instead of acting on a guess."
            )
            return result

        result.status = STATUS_NOT_FOUND
        result.message = (
            "No semantic or visual match for the requested target; nothing was selected."
        )
        return result

    # --------------------------------------------------------------- semantic
    async def _select_semantic(
        self,
        step: StepSpec,
        app: Optional[str],
        window: Optional[str],
        attempts: List[Dict[str, Any]],
    ) -> Optional[Dict[str, Any]]:
        def record(reason: str, **extra: Any) -> None:
            attempts.append({"strategy": STRATEGY_ACCESSIBILITY, "reason": reason, **extra})

        if not step.allow_semantic:
            record("disabled")
            return None
        if not (step.target or "").strip():
            record("no_target", message="The step has no semantic target to look up.")
            return None
        if self.accessibility is None:
            record("unavailable", message="No accessibility controller is configured.")
            return None

        try:
            found = await self._await_atspi(
                lambda: self.accessibility.find(
                    role=step.role,
                    name=step.target,
                    app=step.app or app,
                    window=step.window or window,
                    exact=False,
                    limit=5,
                    require_action=True,
                )
            )
        except AtspiCallError as exc:
            record(exc.reason, message=str(exc))
            return None
        except Exception as exc:  # pragma: no cover - controller-specific
            record("error", message=str(exc))
            return None

        if not isinstance(found, dict) or found.get("status") != "success":
            found = found if isinstance(found, dict) else {}
            record(
                str(found.get("reason") or "unavailable"),
                message=str(found.get("message") or "Accessibility lookup failed."),
            )
            return None

        matches = list(found.get("matches") or [])
        if not matches:
            record("no_match", match_count=0)
            return None
        if len(matches) > 1:
            # Never pick one of several equally plausible elements.
            record("ambiguous_matches", match_count=len(matches))
            return None

        node = matches[0]
        if not list(node.get("actions") or []):
            record("not_actionable", role=node.get("role"), name=node.get("name"))
            return None

        ref_data = node.get("ref")
        try:
            ref = ElementRef.from_dict(ref_data if isinstance(ref_data, dict) else node)
        except Exception as exc:
            record("invalid_reference", message=str(exc))
            return None
        if not ref.path:
            record("invalid_reference", message="Element reference has no child path.")
            return None

        # Re-resolve: AccessibilityController re-walks the path and re-checks
        # role/name, turning a changed UI into reason="stale_element".
        try:
            info = await self._await_atspi(lambda: self.accessibility.element_info(ref))
        except AtspiCallError as exc:
            record(exc.reason, message=str(exc))
            return None
        except Exception as exc:  # pragma: no cover - controller-specific
            record("error", message=str(exc))
            return None

        if not isinstance(info, dict) or info.get("status") != "success":
            info = info if isinstance(info, dict) else {}
            record(
                str(info.get("reason") or "stale_element"),
                message=str(info.get("message") or "Element could not be re-resolved."),
            )
            return None

        element = info.get("element") or {}
        if element.get("actions") is not None and not list(element.get("actions") or []):
            record("not_actionable", role=element.get("role"), name=element.get("name"))
            return None
        if (element.get("states") or {}).get("enabled") is False:
            record("not_actionable", role=element.get("role"), name=element.get("name"),
                   message="Element is disabled.")
            return None

        return {"ref": ref, "element": element}

    # ----------------------------------------------------------------- visual
    async def _select_visual(
        self,
        step: StepSpec,
        window: Optional[str],
        attempts: List[Dict[str, Any]],
    ) -> Tuple[str, Optional[Dict[str, Any]]]:
        def record(reason: str, **extra: Any) -> None:
            attempts.append({"strategy": STRATEGY_VISION, "reason": reason, **extra})

        if not step.allow_vision:
            record("disabled")
            return "none", None
        if self.visual is None:
            record("unavailable", message="No visual controller is configured.")
            return "none", None

        instruction = (step.target or step.verb).strip()
        try:
            located = await self.visual.locate(instruction, window=step.window or window)
        except Exception as exc:  # pragma: no cover - controller-specific
            record("error", message=str(exc))
            return "none", None

        if not isinstance(located, dict) or located.get("status") != "success":
            located = located if isinstance(located, dict) else {}
            record(
                str(located.get("reason") or "not_found"),
                message=str(located.get("message") or "The target was not located on screen."),
            )
            return "none", located or None

        if located.get("requires_clarification"):
            record("requires_clarification", message=str(located.get("message") or ""))
            return "clarify", located

        best = located.get("best")
        if not best or not best.get("desktop"):
            record(
                "no_candidate",
                found=bool(located.get("found")),
                candidate_count=len(located.get("candidates") or []),
            )
            return ("clarify" if located.get("found") else "none"), located

        record("selected", confidence=best.get("confidence"))
        return "selected", located

    # ---------------------------------------------------------------- helpers
    async def _await_atspi(self, factory: Any) -> Any:
        """Awaits one AT-SPI call with an *advisory* deadline.

        A timeout here stops waiting; it cannot stop the worker thread the
        controller already handed the D-Bus call to. With a guard configured,
        admission (bounded fan-out, busy refusal, circuit breaker) is added on
        top; the deadline stays advisory either way.
        """
        if self.guard is not None:
            outcome = await self.guard.run(factory)
            if outcome.ok:
                return outcome.value
            raise AtspiCallError(outcome.status, outcome.message or self._timeout_message())
        awaitable = factory()
        if not self.atspi_timeout or self.atspi_timeout <= 0:
            return await awaitable
        try:
            return await asyncio.wait_for(awaitable, timeout=float(self.atspi_timeout))
        except asyncio.TimeoutError as exc:
            raise AtspiCallError("timeout", self._timeout_message()) from exc

    def _timeout_message(self) -> str:
        timeout = (
            self.guard.operation_timeout
            if self.guard is not None
            else self.atspi_timeout
        )
        return (
            f"Accessibility lookup did not answer within {timeout}s. "
            "The worker thread may still be running (threads cannot be cancelled); "
            "falling back to visual localisation."
        )
