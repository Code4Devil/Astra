"""Step-outcome events for desktop objectives (Phase 4, M2).

One place decides what a step's outcome *means*, so no caller can publish a
success event for an action that was only dispatched:

* ``TaskStepExecuted`` — input was (or was refused after being) dispatched.
  It carries ``ok`` for the actuator's verdict and nothing more.
* ``TaskStepVerified`` — emitted **only** when the verifier produced positive
  evidence that the expectation holds. A step that declared ``expect="none"``
  checked nothing, so it emits neither ``TaskStepVerified`` nor
  ``TaskStepFailed``; only ``TaskStepExecuted`` records it.
* ``TaskStepFailed`` — emitted whenever the step did not end verified: a
  rejected/cancelled execution, an actuator error, or a failed/uncertain
  verification.
* ``TaskStepCompleted`` is deprecated and never emitted here, so a consumer
  cannot mistake "executed" for "the goal was reached".

Recording the :class:`ActionLogEntry` also lives here, keeping the executor and
verifier free of bookkeeping side effects.
"""

from __future__ import annotations

import logging
import time
from typing import Any, Dict, Optional

from astra.computer_control.orchestrator.context import (
    ActionLogEntry,
    StepSpec,
    TaskExecutionContext,
)
from astra.computer_control.orchestrator.execution import ExecutionResult
from astra.computer_control.orchestrator.verification import VerificationResult
from astra.events.events import (
    TaskStepExecuted,
    TaskStepFailed,
    TaskStepStarted,
    TaskStepVerified,
)

logger = logging.getLogger("astra.computer_control.orchestrator.telemetry")


async def _publish(bus: Any, event: Any) -> None:
    """Publishes best-effort; telemetry must never break an objective."""
    if bus is None or event is None:
        return
    try:
        await bus.publish(event)
    except Exception as exc:  # pragma: no cover - bus-specific
        logger.warning("step_event_publish_failed event=%s error=%s", type(event).__name__, exc)


def build_step_started(context: TaskExecutionContext, step: StepSpec) -> TaskStepStarted:
    return TaskStepStarted(
        task_id=context.task_id,
        step_index=context.step_index,
        verb=step.verb,
        target=step.target,
        strategy=str(context.metadata.get("last_strategy") or ""),
    )


async def publish_step_started(bus: Any, context: TaskExecutionContext) -> Optional[TaskStepStarted]:
    """Emits ``TaskStepStarted`` for the context's current step."""
    step = context.current_step
    if step is None:
        return None
    event = build_step_started(context, step)
    await _publish(bus, event)
    return event


async def publish_step_outcome(
    bus: Any,
    context: Optional[TaskExecutionContext],
    step: StepSpec,
    execution: ExecutionResult,
    verification: Optional[VerificationResult] = None,
) -> Dict[str, Any]:
    """Records the action log entry and publishes the step's outcome events.

    Returns the events that were built, so callers (and tests) can assert the
    semantics without a live bus.
    """
    # ``counts_as_verified`` excludes a step that only declared "no expectation":
    # a declaration is not evidence, and it must not fail the step either.
    verified = bool(verification is not None and verification.counts_as_verified)
    no_expectation = bool(verification is not None and verification.declared)
    step_failed = not (execution.ok and (verified or no_expectation))

    if context is not None:
        context.record_action(
            ActionLogEntry(
                step_index=context.step_index,
                verb=step.verb,
                target=step.target,
                strategy=execution.strategy,
                status=execution.status,
                verified=verified,
                detail={
                    "dispatched": execution.dispatched,
                    "ok": execution.ok,
                    "execution_reason": execution.reason or None,
                    "verification": verification.to_dict() if verification else None,
                },
                duration_ms=execution.duration_ms
                + (verification.duration_ms if verification else 0.0),
            )
        )

    task_id = context.task_id if context is not None else ""
    step_index = context.step_index if context is not None else 0
    events: Dict[str, Any] = {}

    if execution.dispatched:
        events["executed"] = TaskStepExecuted(
            task_id=task_id,
            step_index=step_index,
            verb=step.verb,
            target=step.target,
            strategy=execution.strategy,
            status=execution.status,
            ok=execution.ok,
            reason=execution.reason,
            message=execution.message,
            duration_ms=round(execution.duration_ms, 1),
            detail={
                "frame_hash": execution.frame_hash or None,
                "monitor": execution.monitor,
                "relocalised": bool(execution.detail.get("relocalised")),
            },
        )

    if verified and verification is not None:
        events["verified"] = TaskStepVerified(
            task_id=task_id,
            step_index=step_index,
            verb=step.verb,
            target=step.target,
            expectation=verification.expectation,
            outcome=verification.outcome,
            method=verification.method,
            reason=verification.reason,
            message=verification.message,
            evidence=dict(verification.evidence),
        )

    if step_failed:
        if verification is not None and verification.failed:
            reason = verification.reason or "verification_failed"
            message = verification.message or "The expected outcome was not observed."
        elif verification is not None and verification.uncertain:
            reason = verification.reason or "verification_uncertain"
            message = verification.message or "The outcome could not be verified."
        else:
            reason = execution.reason or "execution_failed"
            message = execution.message or "The action could not be executed."
        events["failed"] = TaskStepFailed(
            task_id=task_id,
            step_index=step_index,
            verb=step.verb,
            target=step.target,
            strategy=execution.strategy,
            reason=reason,
            message=message,
            retryable=bool(execution.detail.get("retryable")),
        )

    for event in events.values():
        await _publish(bus, event)
    return events


def outcome_summary(events: Dict[str, Any]) -> str:
    """Short human-readable verdict used in logs and tool output."""
    if "verified" in events:
        return "verified"
    if "failed" in events:
        failed = events["failed"]
        return f"failed: {failed.reason or 'unknown'}"
    if "executed" in events:
        return "executed_unverified"
    return "not_executed"


def now() -> float:  # pragma: no cover - convenience for callers
    return time.time()
