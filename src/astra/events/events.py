"""
Core Event Schemas for Astra 2.0.

All system occurrences within the daemon and between modules are represented
as immutable, strongly-typed events inheriting from BaseEvent.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import IntEnum
from typing import Any, Dict, Optional, Type, Union
import uuid


class EventPriority(IntEnum):
    """
    Priority levels for event bus dispatching.
    Higher values take precedence in queue popping.
    """
    LOW = 0
    NORMAL = 1
    HIGH = 2
    CRITICAL = 3  # Emergency stop, hardware interrupts, security challenges


@dataclass(frozen=True)
class BaseEvent:
    """
    Base class for all internal events.
    Immutable to guarantee thread-safe fanout and audit integrity.
    """
    event_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    timestamp: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    priority: EventPriority = EventPriority.NORMAL
    source: str = "core"

    @classmethod
    def event_type_name(cls) -> str:
        """Returns the canonical dot-separated or snake_case event type identifier."""
        name = cls.__name__
        # Convert CamelCase to dot.notation: e.g. VoiceInputReceived -> voice.input_received
        import re
        s1 = re.sub('(.)([A-Z][a-z]+)', r'\1_\2', name)
        snake = re.sub('([a-z0-9])([A-Z])', r'\1_\2', s1).lower()
        return snake

    def to_dict(self) -> Dict[str, Any]:
        """Serializes event metadata and payload to a dictionary."""
        data: Dict[str, Any] = {
            "event_type": self.event_type_name(),
            "event_id": self.event_id,
            "timestamp": self.timestamp.isoformat(),
            "priority": self.priority.name,
            "priority_value": int(self.priority.value),
            "source": self.source,
        }
        for k, v in self.__dict__.items():
            if k in data:
                continue
            if isinstance(v, datetime):
                data[k] = v.isoformat()
            elif isinstance(v, IntEnum):
                data[k] = v.name
            else:
                data[k] = v
        return data


# --- Voice Pipeline Events ---

@dataclass(frozen=True)
class VoiceInputReceived(BaseEvent):
    """Emitted when speech-to-text transcription successfully completes."""
    transcript: str = ""
    duration_ms: float = 0.0
    confidence: float = 1.0
    raw_audio_bytes_length: Optional[int] = None
    source: str = "voice.stt"


@dataclass(frozen=True)
class VoiceStateChanged(BaseEvent):
    """Emitted during audio pipeline state transitions (listening, speaking, idle)."""
    state: str = "IDLE"  # IDLE, LISTENING, TRANSCRIBING, SPEAKING
    previous_state: Optional[str] = None
    source: str = "voice.pipeline"


@dataclass(frozen=True)
class CompanionVoiceEvent(BaseEvent):
    """Emitted for companion UI teleprompter and state sync."""
    action: str = ""  # listening_start, listening_stop, interim_transcript, transcript, stream_token, dictated, reply, no_speech
    state: str = ""
    mode: str = "command"
    text: str = ""
    delta: str = ""
    response: str = ""
    crux: str = ""
    full_response: str = ""
    prompt: str = ""
    typed: str = ""
    duration: float = 0.0
    source: str = "voice.companion"

    @classmethod
    def event_type_name(cls) -> str:
        return "perception.voice.state"

    def to_dict(self) -> Dict[str, Any]:
        base = super().to_dict()
        base["data"] = {
            "action": self.action,
            "state": self.state,
            "mode": self.mode,
            "text": self.text or self.prompt,
            "delta": self.delta,
            "response": self.response,
            "prompt": self.prompt or self.text,
            "typed": self.typed,
            "duration": self.duration,
            "timestamp": self.timestamp.isoformat(),
        }
        return base


# --- Desktop & Perception Events ---

@dataclass(frozen=True)
class WindowChanged(BaseEvent):
    """Emitted by Hyprland IPC listener when the active desktop window changes."""
    window_class: str = ""
    title: str = ""
    workspace_id: Union[int, str] = 1
    pid: Optional[int] = None
    address: Optional[str] = None
    source: str = "perception.hyprland"


@dataclass(frozen=True)
class ScreenContextUpdated(BaseEvent):
    """Emitted when change-triggered screen capture & local OCR extraction finishes."""
    window_class: str = ""
    extracted_text: str = ""
    ocr_confidence: float = 1.0
    frame_hash: Optional[str] = None
    source: str = "perception.screen"


# --- Task & Project Orchestration Events ---

@dataclass(frozen=True)
class TaskCreated(BaseEvent):
    """Emitted when a new multi-step task is scheduled or queued."""
    task_id: str = ""
    project_id: Optional[str] = None
    tool_name: str = ""
    parameters: Dict[str, Any] = field(default_factory=dict)
    source: str = "orchestrator"


@dataclass(frozen=True)
class TaskCompleted(BaseEvent):
    """Emitted when a task finishes execution successfully."""
    task_id: str = ""
    project_id: Optional[str] = None
    tool_name: str = ""
    result: Any = None
    execution_time_ms: float = 0.0
    source: str = "orchestrator"


@dataclass(frozen=True)
class TaskFailed(BaseEvent):
    """Emitted when a task encounters an unhandled execution error."""
    task_id: str = ""
    project_id: Optional[str] = None
    tool_name: str = ""
    error: str = ""
    traceback: Optional[str] = None
    source: str = "orchestrator"


# --- Desktop task step lifecycle (Phase 4 computer-control orchestrator) ---
# Additive: existing task events above remain the task-level contract; these
# describe individual planned steps and their verification outcome.

@dataclass(frozen=True)
class TaskStepStarted(BaseEvent):
    """Emitted when a desktop task begins executing one planned step."""
    task_id: str = ""
    step_index: int = 0
    verb: str = ""
    target: str = ""
    strategy: str = ""
    source: str = "computer_control.orchestrator"


@dataclass(frozen=True)
class TaskStepCompleted(BaseEvent):
    """Deprecated: superseded by ``TaskStepExecuted`` + ``TaskStepVerified``.

    Kept for backwards-compatible imports only. The Phase 4 orchestrator never
    emits it, because a single "completed" event with a ``verified`` flag made
    it too easy to treat a dispatched action as a successful step.
    """

    DEPRECATED = True
    task_id: str = ""
    step_index: int = 0
    verb: str = ""
    target: str = ""
    strategy: str = ""
    verified: bool = False
    duration_ms: float = 0.0
    detail: Dict[str, Any] = field(default_factory=dict)
    source: str = "computer_control.orchestrator"


@dataclass(frozen=True)
class TaskStepExecuted(BaseEvent):
    """Emitted when a step's input was dispatched (accepted or refused).

    This is an *actuation* fact only: ``ok`` is the actuator's verdict and says
    nothing about whether the step's goal was reached. Success requires a
    matching ``TaskStepVerified``.
    """
    task_id: str = ""
    step_index: int = 0
    verb: str = ""
    target: str = ""
    strategy: str = ""
    status: str = ""
    ok: bool = False
    reason: str = ""
    message: str = ""
    duration_ms: float = 0.0
    detail: Dict[str, Any] = field(default_factory=dict)
    source: str = "computer_control.orchestrator"


@dataclass(frozen=True)
class TaskStepVerified(BaseEvent):
    """Emitted only with positive evidence that a step's expectation holds."""
    task_id: str = ""
    step_index: int = 0
    verb: str = ""
    target: str = ""
    expectation: str = ""
    outcome: str = ""
    method: str = ""
    reason: str = ""
    message: str = ""
    evidence: Dict[str, Any] = field(default_factory=dict)
    source: str = "computer_control.orchestrator"


@dataclass(frozen=True)
class TaskStepFailed(BaseEvent):
    """Emitted when a desktop step could not be selected, executed or verified."""
    task_id: str = ""
    step_index: int = 0
    verb: str = ""
    target: str = ""
    strategy: str = ""
    reason: str = ""
    message: str = ""
    retryable: bool = False
    source: str = "computer_control.orchestrator"


# --- Security & Approval Events ---

@dataclass(frozen=True)
class SecurityChallengeIssued(BaseEvent):
    """Emitted when a Tier-2 privileged action requires human confirmation."""
    challenge_id: str = ""
    tool_name: str = ""
    parameters: Dict[str, Any] = field(default_factory=dict)
    expires_at: Optional[datetime] = None
    risk_reason: str = ""
    nonce: str = ""
    priority: EventPriority = EventPriority.HIGH
    source: str = "security.gateway"


@dataclass(frozen=True)
class SecurityChallengeResolved(BaseEvent):
    """Emitted when a human confirms or denies a pending security challenge."""
    challenge_id: str = ""
    approved: bool = False
    resolved_by: str = "user"
    nonce: Optional[str] = None
    priority: EventPriority = EventPriority.HIGH
    source: str = "security.gateway"


@dataclass(frozen=True)
class EmergencyStopTriggered(BaseEvent):
    """
    Emitted on kill-switch activation.
    Highest priority event; aborts running actuators and revokes pending challenges.
    """
    trigger_source: str = "manual"
    reason: str = "Emergency stop activated by user"
    priority: EventPriority = EventPriority.CRITICAL
    source: str = "security.gateway"


# --- Proactive Reminders & Diagnostics ---

@dataclass(frozen=True)
class ReminderTriggered(BaseEvent):
    """Emitted by internal scheduler when a time-based or contextual reminder fires."""
    reminder_id: str = ""
    title: str = ""
    notes: Optional[str] = None
    due_time: Optional[datetime] = None
    priority: EventPriority = EventPriority.HIGH
    source: str = "scheduler"


@dataclass(frozen=True)
class SystemHeartbeat(BaseEvent):
    """Periodic diagnostics heartbeat detailing daemon resource consumption."""
    uptime_seconds: float = 0.0
    memory_rss_mb: float = 0.0
    cpu_percent: float = 0.0
    priority: EventPriority = EventPriority.LOW
    source: str = "core.daemon"


# --- Real-World Ecosystem & Phone Integration Events ---

@dataclass(frozen=True)
class PhoneDeviceStatusChanged(BaseEvent):
    """Emitted when phone connectivity or pairing state changes."""
    device_id: str = ""
    device_name: str = ""
    is_paired: bool = False
    is_reachable: bool = False
    battery_pct: Optional[int] = None
    priority: EventPriority = EventPriority.NORMAL
    source: str = "integration.phone"


@dataclass(frozen=True)
class IncomingCallReceived(BaseEvent):
    """Emitted when an incoming phone call is detected on Android device."""
    caller_name: str = ""
    phone_number: str = ""
    priority: EventPriority = EventPriority.CRITICAL
    source: str = "integration.phone"


@dataclass(frozen=True)
class MissedCallReceived(BaseEvent):
    """Emitted when a missed call notification arrives."""
    caller_name: str = ""
    phone_number: str = ""
    priority: EventPriority = EventPriority.HIGH
    source: str = "integration.phone"


@dataclass(frozen=True)
class SmsReceived(BaseEvent):
    """Emitted when a new SMS message arrives."""
    sender_name: str = ""
    phone_number: str = ""
    message_text: str = ""
    priority: EventPriority = EventPriority.HIGH
    source: str = "integration.phone"
