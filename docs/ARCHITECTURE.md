# Astra 2.0 — System Architecture

## 1. System Topology Overview

Astra 2.0 is structured as an **event-driven, decoupled system**. The internal modules are standalone Python services communicating over an in-process, asynchronous Event Bus. The external communication layer (FastAPI) acts solely as an ingress/egress adapter for user interfaces, not as the internal bus for core operations.

```
 ┌────────────────────────────────────────────────────────────────────────────────────────┐
 │                                   USER INTERFACES                                      │
 │   Global Hotkey (Hold R-Ctrl)  │  Wayland Floating Overlay  │  REST API  │  SSE Stream │
 └───────────────────────────────────────────┬────────────────────────────────────────────┘
                                             │ HTTP / SSE / Unix Socket
 ┌───────────────────────────────────────────▼────────────────────────────────────────────┐
 │                     FASTAPI SERVICE BOUNDARY (astra-daemon)                            │
 │     /api/v2/chat  │  /api/v2/voice  │  /api/v2/screen  │  /api/v2/tasks  │  /api/v2/memory │
 └───────┬────────────────────────────────────────────────────────────────────────────────┘
         │ Adapts External HTTP/SSE to Internal Event Bus
 ┌───────▼────────────────────────────────────────────────────────────────────────────────┐
 │                       INTERNAL ASYNC EVENT BUS (Core Hub)                              │
 │   Event Dispatcher  │  Channel Subscriptions  │  Error Dead-Letter  │  Audit Logger    │
 └───────┬──────────────────────┬───────────────────────┬──────────────────────────┬──────┘
         │                      │                       │                          │
 ┌───────▼──────────────┐┌──────▼──────────────┐┌───────▼───────────────┐┌─────────▼──────┐
 │   VOICE ENGINE       ││  DESKTOP AWARENESS  ││     BRAIN & LLM       ││  MEMORY ENGINE │
 │ • faster-whisper STT ││ • Hyprland Socket2  ││ • OpenAI Tool-Calling ││ • SQLAlchemy   │
 │ • Silero VAD         ││ • XDG Portal Video  ││ • Ollama Fallback     ││ • SQLite + FTS5│
 │ • Piper Neural TTS   ││ • PipeWire Consumer ││ • Context Assembler   ││ • sqlite-vec   │
 │ • PipeWire Playback  ││ • Local OCR Engine  ││ • Model Router        ││ • 5 Tiers      │
 └──────────────────────┘└─────────────────────┘└───────┬───────────────┘└────────────────┘
                                                        │ Dispatches Tool Requests
                                                ┌───────▼───────────────┐
                                                │   SECURITY GATEWAY    │
                                                │ • Risk Policy (T0-T2) │
                                                │ • User Approval Token │
                                                │ • Path Restrictions   │
                                                └───────┬───────────────┘
                                                        │ Authorized Calls
                                                ┌───────▼───────────────┐
                                                │   ACTUATORS / TOOLS   │
                                                │ • Scoped File System  │
                                                │ • Hyprland Window Mgr │
                                                │ • Media & Volume (WP) │
                                                │ • Sandboxed Shell/Git │
                                                └───────────────────────┘
```

---

## 2. Decoupled Core Services vs. FastAPI Service Boundary

### 2.1 The Anti-Pattern Avoided
In naive designs, internal components invoke each other over local HTTP endpoints (e.g., Voice engine sending HTTP requests to Brain, which sends HTTP requests to Memory). This introduces serialization overhead, connection pool limits, socket exhaustion, and complex cascading failure modes.

### 2.2 The Astra 2.0 Ingress/Egress Pattern
* **Internal Services:** All core Python classes (`MemoryService`, `BrainService`, `ScreenService`, `VoiceService`, `SecurityGateway`, `ToolRegistry`) instantiate within the single background daemon process and interact directly via the in-process **Async Event Bus** and Python async method calls.
* **FastAPI Service Boundary:** FastAPI is strictly an **adapter layer** located in `src/astra/api/`. It exposes REST endpoints and Server-Sent Events (SSE) to external clients (the GTK overlay, CLI scripts, and third-party tools). It translates incoming HTTP requests into internal service calls and translates internal bus events into outbound SSE/WebSocket frames.

---

## 3. The Asynchronous Internal Event Bus

### 3.1 Architectural Principles
* **Non-Blocking Dispatch:** Events are published onto an asynchronous queue processed by dedicated worker tasks using `asyncio`.
* **Strongly-Typed Schemas:** Every event inherits from an immutable `BaseEvent` dataclass with unique UUIDs, ISO-8601 timestamps, and typed payloads.
* **Publish-Subscribe Fanout:** Services subscribe to specific event types or wildcards (`*`). Multiple subscribers can process the same event concurrently without blocking the publisher.
* **Error Containment:** An uncaught exception in a single event subscriber is logged and directed to a Dead Letter handler; it never halts the dispatcher or impacts other subscribers.

### 3.2 Core Event Schemas

```python
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, Optional
import uuid

class EventPriority(Enum):
    LOW = 0
    NORMAL = 1
    HIGH = 2
    CRITICAL = 3  # Emergency stop, hardware interrupts

@dataclass(frozen=True)
class BaseEvent:
    event_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    timestamp: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    priority: EventPriority = EventPriority.NORMAL
```

#### Event Catalog
1. **`VoiceInputReceived`**: Emitted when STT transcription finishes.
   * Payload: `raw_audio_bytes_length`, `transcript`, `duration_ms`, `confidence`.
2. **`VoiceStateChanged`**: Emitted during microphone transitions.
   * Payload: `state` (`IDLE`, `LISTENING`, `TRANSCRIBING`, `SPEAKING`).
3. **`WindowChanged`**: Emitted by Hyprland IPC worker on window switch.
   * Payload: `window_class`, `title`, `workspace_id`, `pid`, `address`.
4. **`ScreenContextUpdated`**: Emitted when change-triggered OCR completes.
   * Payload: `window_class`, `extracted_text`, `ocr_confidence`, `frame_hash`.
5. **`TaskCreated` / `TaskCompleted` / `TaskFailed`**: Emitted during multi-step task execution.
   * Payload: `task_id`, `project_id`, `tool_name`, `parameters`, `result`, `error`.
6. **`SecurityChallengeIssued`**: Emitted when a Tier-2 action requires approval.
   * Payload: `challenge_id`, `tool_name`, `parameters`, `expires_at`, `risk_reason`.
7. **`SecurityChallengeResolved`**: Emitted when user confirms or rejects.
   * Payload: `challenge_id`, `approved`, `resolved_by`.
8. **`ReminderTriggered`**: Emitted by internal cron/scheduler.
   * Payload: `reminder_id`, `title`, `notes`, `due_time`.
9. **`EmergencyStopTriggered`**: Emitted on kill switch activation.
   * Payload: `trigger_source`, `timestamp`.

### 3.3 Event Lifecycle & Flow

```
[Publisher]
    │
    ▼
[event_bus.publish(event)]
    │
    ├── Enqueue to asyncio.PriorityQueue
    │
    ▼
[Worker Loop: _dispatch_worker()]
    │
    ├── Match Subscribers by Event Class
    │
    ├── asyncio.gather(*[sub(event) for sub in matching_subscribers], return_exceptions=True)
    │
    ├── For each result:
    │      ├─ If Exception: Logger.error + Dead Letter Queue
    │      └─ If Success: Continue
    │
    ▼
[Audit Logging Worker: Records sensitive events to SQLite]
```

---

## 4. AI Reasoning vs. Deterministic Execution Boundary

A core failure mode of early AI assistants is giving the LLM direct access to system shells or conflating reasoning with execution. Astra 2.0 maintains a strict, architectural firebreak:

```
┌────────────────────────────────────────────────────────┐
│               PROBABILISTIC REASONING (LLM)            │
│ • Synthesizes user intent                              │
│ • Contextualizes active window & retrieved memories    │
│ • Proposes a plan via structured Tool Calls            │
│ • Cannot execute code, manipulate files, or run shells │
└───────────────────────────┬────────────────────────────┘
                            │ Proposes ToolCall JSON
                            ▼
┌────────────────────────────────────────────────────────┐
│            DETERMINISTIC SECURITY GATEWAY              │
│ • Validates schema against Pydantic model              │
│ • Checks permission tiers (Tier 0 / 1 / 2)             │
│ • Enforces path whitelist & checks active blacklists   │
│ • Demands cryptographic human approval for Tier 2      │
└───────────────────────────┬────────────────────────────┘
                            │ Dispatches Authorized Tool
                            ▼
┌────────────────────────────────────────────────────────┐
│             DETERMINISTIC ACTUATORS (Tools)            │
│ • Hardened Python functions                            │
│ • Scoped filesystem manipulations                      │
│ • Validated window movement commands                   │
│ • Subprocess isolation with timeouts and clean env     │
└────────────────────────────────────────────────────────┘
```

1. **The LLM is an Advisor, Not an Operator:** The model can only emit structured function-call requests (`tools: [{name: "filesystem_write", arguments: {...}}]`).
2. **Schema & Argument Sanitization:** Arguments are parsed into strict Pydantic v2 schemas before execution. Any type mismatch or extra field fails immediately before hitting the OS.
3. **Deterministic Actuators:** Actuators are pure Python routines executing via standard system libraries. They do not invoke shells (`shell=False`) and run within pre-verified directory boundaries.

---

## 5. Failure Recovery, Crash Loops & Resilience

### 5.1 Service Supervision via systemd
Astra 2.0 leverages systemd user services for supervision:
```ini
[Unit]
Description=Astra 2.0 Personal AI Daemon
After=network.target pipewire.service
PartOf=graphical-session.target

[Service]
Type=simple
ExecStart=%h/.local/bin/astra daemon run
Restart=on-failure
RestartSec=2s
StartLimitIntervalSec=60s
StartLimitBurst=5
Environment=PYTHONUNBUFFERED=1
LimitNOFILE=65535

[Install]
WantedBy=default.target
```

### 5.2 Crash Loop Protection
* **Exponential Backoff:** If the daemon crashes more than 5 times in 60 seconds (`StartLimitBurst`), systemd halts automatic restarts to prevent CPU thrashing.
* **Safe Mode Recovery:** Upon detecting repeated abnormal terminations, the daemon checks `$XDG_STATE_HOME/astra/crash_counter`. If `count >= 3`, Astra starts in **Safe Mode**:
  * Voice listening and change-triggered screen capture are disabled.
  * Only SQLite memory and external REST API remain online to allow diagnostics and repair.

### 5.3 State Reconciliation & Crash Checkpointing
* **SQLite Write-Ahead Logging (WAL):** Prevents database corruption upon sudden power loss or process kill (`SIGKILL`).
* **Active Task Recovery:** Tasks marked `in_progress` in SQLite during a crash are marked `interrupted` upon restart, notifying the user rather than leaving corrupted zombie states.
