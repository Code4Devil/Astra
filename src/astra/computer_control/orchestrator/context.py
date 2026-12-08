"""
Task execution state for Astra's computer-control orchestrator (Phase 4, M1).

This module is intentionally dependency-free: it owns data, never I/O. Capture,
input, accessibility and vision all stay in their Phase 1-3 implementations; the
orchestrator only records what was planned, observed and attempted so a desktop
objective can be tracked, verified, cancelled and audited.

A ``StepSpec`` never carries screen coordinates. Coordinates are evidence the
vision layer produces at selection time and must be re-validated before use, so
they cannot be authored by a planner (or an LLM) ahead of time.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

DEFAULT_TASK_TIMEOUT_SECONDS = 120.0
MAX_TASK_TIMEOUT_SECONDS = 600.0

#: Supported step verbs. Each maps to an existing actuator/semantic action; the
#: orchestrator never invents new input primitives.
STEP_VERBS = frozenset(
    {
        "click",
        "set_text",
        "type_text",
        "key",
        "focus",
        "scroll",
        "open_app",
        "wait",
    }
)

#: Expected outcomes a verifier can check for a step.
STEP_EXPECTATIONS = frozenset(
    {
        "any_change",
        "window_changed",
        "screen_changed",
        "text_present",
        "element_state",
        "element_gone",
        "none",
    }
)

#: How many observations are retained per task (bounded to keep tool output small).
MAX_OBSERVATIONS = 12


class TaskStopped(RuntimeError):
    """Base class for a task that must not continue."""


class TaskCancelled(TaskStopped):
    """Raised when a task's cancellation event is set."""


class TaskExpired(TaskStopped):
    """Raised when a task exceeds its deadline."""


@dataclass(frozen=True)
class StepSpec:
    """One planned desktop step.

    Deliberately coordinate-free: ``target`` is a semantic description ("the
    Send button", "Search field") that the selector resolves through AT-SPI or
    vision at execution time.
    """

    verb: str
    target: str = ""
    #: Literal text for set_text/type_text, or a shortcut for ``key``.
    value: Optional[str] = None
    #: Repetition/count for verbs that take one: scroll steps, ``key`` repeats
    #: and wait seconds. Additive in M2; ``None`` means "the verb's default".
    amount: Optional[int] = None
    #: Optional AT-SPI hints.
    role: Optional[str] = None
    app: Optional[str] = None
    window: Optional[str] = None
    #: Verification contract evaluated after execution.
    expect: str = "any_change"
    #: Text to look for when ``expect == "text_present"``.
    expect_text: Optional[str] = None
    #: Strategy permissions.
    allow_semantic: bool = True
    allow_vision: bool = True

    def __post_init__(self) -> None:
        verb = (self.verb or "").strip().lower()
        if verb not in STEP_VERBS:
            raise ValueError(
                f"Unknown step verb '{self.verb}'. Supported: {sorted(STEP_VERBS)}"
            )
        object.__setattr__(self, "verb", verb)
        expect = (self.expect or "any_change").strip().lower()
        if expect not in STEP_EXPECTATIONS:
            raise ValueError(
                f"Unknown expectation '{self.expect}'. Supported: {sorted(STEP_EXPECTATIONS)}"
            )
        object.__setattr__(self, "expect", expect)
        if expect == "text_present" and not (self.expect_text or "").strip():
            raise ValueError("expect='text_present' requires expect_text")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "verb": self.verb,
            "target": self.target,
            "value": self.value,
            "amount": self.amount,
            "role": self.role,
            "app": self.app,
            "window": self.window,
            "expect": self.expect,
            "expect_text": self.expect_text,
            "allow_semantic": self.allow_semantic,
            "allow_vision": self.allow_vision,
        }


@dataclass
class ActionLogEntry:
    """Structured record of one attempted step."""

    step_index: int
    verb: str
    target: str
    strategy: str
    status: str
    verified: bool = False
    detail: Dict[str, Any] = field(default_factory=dict)
    started_at: float = field(default_factory=time.time)
    duration_ms: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "step_index": self.step_index,
            "verb": self.verb,
            "target": self.target,
            "strategy": self.strategy,
            "status": self.status,
            "verified": self.verified,
            "duration_ms": round(self.duration_ms, 1),
        }
        if self.detail:
            payload["detail"] = self.detail
        return payload


@dataclass
class TaskExecutionContext:
    """Mutable state for one desktop objective."""

    objective: str
    task_id: str = field(default_factory=lambda: f"dt-{uuid.uuid4().hex[:10]}")
    timeout_seconds: float = DEFAULT_TASK_TIMEOUT_SECONDS
    steps: List[StepSpec] = field(default_factory=list)
    step_index: int = 0
    created_at: float = field(default_factory=time.time)
    cancel_event: asyncio.Event = field(default_factory=asyncio.Event)
    cancel_reason: str = ""
    observations: List[Dict[str, Any]] = field(default_factory=list)
    action_log: List[ActionLogEntry] = field(default_factory=list)
    #: Identity of the window/frame the plan is grounded in.
    window_identity: Dict[str, Any] = field(default_factory=dict)
    frame_hash: str = ""
    metadata: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.objective = (self.objective or "").strip()
        if not self.objective:
            raise ValueError("A desktop task needs a non-empty objective.")
        try:
            timeout = float(self.timeout_seconds)
        except (TypeError, ValueError):
            timeout = DEFAULT_TASK_TIMEOUT_SECONDS
        self.timeout_seconds = max(1.0, min(MAX_TASK_TIMEOUT_SECONDS, timeout))

    # ------------------------------------------------------------- lifecycle
    @property
    def deadline(self) -> float:
        """Monotonic wall-clock deadline (time.time based) for this task."""
        return self.created_at + self.timeout_seconds

    def remaining_seconds(self) -> float:
        return max(0.0, self.deadline - time.time())

    @property
    def is_expired(self) -> bool:
        return self.remaining_seconds() <= 0.0

    @property
    def is_cancelled(self) -> bool:
        return self.cancel_event.is_set()

    @property
    def is_stopped(self) -> bool:
        return self.is_cancelled or self.is_expired

    def cancel(self, reason: str = "cancelled by user") -> None:
        """Requests cancellation. Safe to call more than once."""
        if not self.cancel_event.is_set():
            self.cancel_reason = reason
        self.cancel_event.set()

    def raise_if_stopped(self) -> None:
        """Raises when the task may not continue."""
        if self.is_cancelled:
            raise TaskCancelled(self.cancel_reason or "Task cancelled.")
        if self.is_expired:
            raise TaskExpired(
                f"Task exceeded its {self.timeout_seconds:.0f}s deadline."
            )

    # ----------------------------------------------------------------- steps
    @property
    def current_step(self) -> Optional[StepSpec]:
        if 0 <= self.step_index < len(self.steps):
            return self.steps[self.step_index]
        return None

    @property
    def is_complete(self) -> bool:
        return self.step_index >= len(self.steps)

    @property
    def steps_completed(self) -> int:
        return min(self.step_index, len(self.steps))

    def add_step(self, step: StepSpec) -> StepSpec:
        self.steps.append(step)
        return step

    def advance_step(self) -> None:
        self.step_index += 1

    # ---------------------------------------------------------- observations
    def record_observation(self, source: str, payload: Dict[str, Any] | None = None) -> Dict[str, Any]:
        """Stores one bounded observation (window, frame, OCR, element state)."""
        record = {
            "source": source,
            "at": round(time.time(), 3),
            "payload": payload or {},
        }
        self.observations.append(record)
        if len(self.observations) > MAX_OBSERVATIONS:
            del self.observations[: len(self.observations) - MAX_OBSERVATIONS]
        return record

    def remember_frame(self, frame_hash: str, window_identity: Dict[str, Any] | None = None) -> None:
        """Pins the frame/window identity a visual action was grounded in."""
        if frame_hash:
            self.frame_hash = frame_hash
        if window_identity is not None:
            self.window_identity = dict(window_identity)

    def frame_is_current(self, frame_hash: str) -> bool:
        """True when ``frame_hash`` matches the frame this task last observed."""
        return bool(frame_hash) and frame_hash == self.frame_hash

    def record_action(self, entry: ActionLogEntry) -> ActionLogEntry:
        self.action_log.append(entry)
        return entry

    # --------------------------------------------------------------- reporting
    def to_dict(self) -> Dict[str, Any]:
        current = self.current_step
        return {
            "task_id": self.task_id,
            "objective": self.objective,
            "status": self.status,
            "step_index": self.step_index,
            "step_count": len(self.steps),
            "current_step": current.to_dict() if current else None,
            "steps_completed": self.steps_completed,
            "timeout_seconds": self.timeout_seconds,
            "remaining_seconds": round(self.remaining_seconds(), 1),
            "cancelled": self.is_cancelled,
            "cancel_reason": self.cancel_reason or None,
            "window_identity": self.window_identity or None,
            "frame_hash": self.frame_hash or None,
            "observations": list(self.observations),
            "actions": [entry.to_dict() for entry in self.action_log],
        }

    @property
    def status(self) -> str:
        if self.is_cancelled:
            return "cancelled"
        if self.is_expired:
            return "expired"
        if not self.steps:
            # A plan may be attached after the context is created.
            return "pending"
        if self.is_complete:
            return "complete"
        return "running"
