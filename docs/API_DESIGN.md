# Astra 2.0 — API & Service Boundary Specification

## 1. Service Boundary Architecture

The external interface of Astra 2.0 is exposed via **FastAPI** (`src/astra/api/`). It provides a strictly typed, OpenAPI-documented boundary for clients:
- **Wayland Floating Overlay (`astra-overlay`)**
- **Command-Line Interface (`astra`)**
- **Desktop Hotkey Handlers**
- **Custom User Scripts & Integrations**

Internal modules never communicate via HTTP; they use direct asynchronous calls and the internal Event Bus. The FastAPI layer acts purely as an adapter between the external world and the internal bus.

```
┌────────────────────────────────────────────────────────┐
│                      HTTP CLIENTS                      │
│   Wayland Companion  │  CLI Tool  │  Desktop Scripts   │
└───────────────────────────┬────────────────────────────┘
                            │ REST / SSE
┌───────────────────────────▼────────────────────────────┐
│                    FASTAPI INGRESS                     │
│  • Pydantic v2 Validation   • Bearer Token / Unix Cred │
│  • Rate Limiting            • OpenAPI 3.1 Spec         │
└───────────────────────────┬────────────────────────────┘
                            │ Dispatches to
┌───────────────────────────▼────────────────────────────┐
│                  INTERNAL EVENT BUS                    │
└────────────────────────────────────────────────────────┘
```

---

## 2. Authentication & Transport Security

* **Network Binding:** Defaults to loopback only: `127.0.0.1:8765`.
* **Optional Unix Domain Socket:** Can bind to `$XDG_RUNTIME_DIR/astra/daemon.sock` with `0600` user permissions.
* **Local Auth Token:** On startup, the daemon generates a cryptographically secure random session token saved to `$XDG_RUNTIME_DIR/astra/session.token` with `0600` permissions. All incoming requests must supply this token in the header:
  `Authorization: Bearer <session_token>`
  *(Calls from the local CLI read this token automatically).*

---

## 3. Complete REST Endpoint Catalog

### 3.1 Chat & Autonomous Reasoning (`/api/v2/chat`)

#### `POST /api/v2/chat/completions`
Dispatches a natural language prompt into the reasoning engine. Supports streaming and tool execution.

**Request Schema (`ChatRequest`):**
```json
{
  "prompt": "Inspect the failing test in project Astra and fix line 42",
  "session_id": "optional-uuid",
  "stream": true,
  "include_screen_context": true
}
```

**Response Schema (`ChatResponse` - Non-streaming):**
```json
{
  "message_id": "msg-8f92-4d1a",
  "role": "assistant",
  "content": "I inspected the tests in `tests/test_memory.py`. Line 42 failed due to an unhandled null constraint. I have prepared a patch.",
  "tool_calls_executed": [
    {
      "tool": "terminal_execute",
      "parameters": {"command": "pytest tests/test_memory.py"},
      "status": "success",
      "security_tier": 1
    }
  ],
  "pending_challenge": null,
  "execution_time_ms": 1420.5
}
```

---

### 3.2 Voice Pipeline (`/api/v2/voice`)

#### `POST /api/v2/voice/stt`
Accepts raw audio bytes (WAV, WebM, OGG) and transcribes using `faster-whisper`.
* **Headers:** `Content-Type: audio/wav` (or multipart)
* **Response:** `{"transcript": "open the browser and search for pytest", "duration_ms": 2300, "confidence": 0.98}`

#### `POST /api/v2/voice/tts`
Synthesizes speech using Piper neural TTS and plays directly to PipeWire or returns raw PCM/WAV.
* **Request:** `{"text": "Tests completed successfully. All 32 passed.", "voice": "en_US-lessac-medium", "play_system_audio": true}`
* **Response:** `{"status": "playing", "duration_seconds": 2.4, "audio_url": "/api/v2/voice/cache/8a9f.wav"}`

#### `POST /api/v2/voice/hotkey`
Manages the global Push-to-Talk hardware hotkey state (Hold Right Ctrl).
* **Request:** `{"key": "Control_R", "state": "down" | "up"}`
* **Response:** `{"status": "recording_started" | "transcribing"}`

---

### 3.3 Desktop & Screen Context (`/api/v2/screen`)

#### `GET /api/v2/screen/context`
Returns the active window context and locally extracted OCR text.
* **Response:**
  ```json
  {
    "active_window": {
      "class": "code",
      "title": "src/astra/memory/engine.py — Astra",
      "workspace": 1,
      "is_blacklisted": false
    },
    "ocr_context": "class MemoryService:\n    async def recall(self, query: str):",
    "captured_at": "2026-11-21T23:00:00Z"
  }
  ```

#### `POST /api/v2/screen/privacy`
Toggles active privacy mode (disabling vision capture).
* **Request:** `{"privacy_mode": true}`
* **Response:** `{"privacy_mode": true, "indicator_status": "shield_active"}`

---

### 3.4 Project & Task Management (`/api/v2/projects`, `/api/v2/tasks`)

#### `GET /api/v2/projects`
Lists all tracked projects, statuses, and completion percentages.

#### `POST /api/v2/projects`
Creates or tracks a new project directory.
* **Request:** `{"name": "Astra 2.0", "root_path": "/home/user/Desktop/Astra", "git_remote": "origin"}`

#### `GET /api/v2/tasks?project_id=<id>&status=<status>`
Filters tasks.

#### `PATCH /api/v2/tasks/{task_id}`
Updates task status (`pending`, `in_progress`, `completed`, `blocked`).

---

### 3.5 Memory System (`/api/v2/memory`)

#### `GET /api/v2/memory/search?q=<query>&category=<category>&limit=10`
Performs hybrid FTS5 and vector retrieval.
* **Response:**
  ```json
  {
    "query": "database connection timeout",
    "results": [
      {
        "id": "mem-1902",
        "category": "project",
        "key": "db_timeout_config",
        "content": "SQLite busy_timeout is set to 5000ms in WAL mode.",
        "score": 0.92,
        "importance": 1.2
      }
    ]
  }
  ```

#### `POST /api/v2/memory/remember`
Explicitly records a fact.
* **Request:** `{"category": "long_term", "key": "favorite_theme", "content": "Dark transparent neon cyan"}`

#### `DELETE /api/v2/memory/{id}`
Removes a specific memory fact.

#### `POST /api/v2/memory/forget`
Bulk-deletes context associated with a project or keyword ("Right to be Forgotten").

---

### 3.6 Security & Approvals (`/api/v2/security`)

#### `GET /api/v2/security/challenges`
Lists pending Tier 2 human authorization challenges.

#### `POST /api/v2/security/challenges/{challenge_id}/resolve`
Approves or rejects a pending Tier 2 tool call.
* **Request:** `{"approved": true, "nonce": "d829f0a2-..."}`
* **Response:** `{"status": "dispatched" | "aborted"}`

#### `POST /api/v2/security/emergency_stop`
Global emergency stop: kills running sub-processes and revokes all active challenges.
* **Response:** `{"status": "emergency_stop_executed", "processes_killed": 2, "challenges_revoked": 1}`

---

### 3.7 System & Diagnostics (`/api/v2/system`)

#### `GET /api/v2/system/health`
Returns daemon uptime, memory RSS, CPU percentage, active models, and service states.
* **Response:**
  ```json
  {
    "status": "healthy",
    "uptime_seconds": 84210,
    "memory_rss_mb": 142.3,
    "cpu_percent": 0.4,
    "llm_provider": "openai",
    "primary_model": "gpt-4o",
    "stt_engine": "faster-whisper:base.en",
    "tts_engine": "piper:lessac"
  }
  ```

---

## 4. Real-Time Streaming Protocol (Server-Sent Events)

### 4.1 Endpoint: `GET /api/v2/events`
Streams live internal bus events formatted as Server-Sent Events (SSE).

**SSE Event Wire Format:**
```
event: perception.voice.state
data: {"action": "listening_start", "timestamp": "2026-11-21T23:00:00Z"}

event: reasoning.token
data: {"token": "I", "message_id": "msg-1"}

event: reasoning.token
data: {"token": " found", "message_id": "msg-1"}

event: security.challenge
data: {"challenge_id": "ch-99", "tool": "git_push", "risk": "Level 2: Network & Remote Git Changes"}
```

Clients reconnect with `Last-Event-ID` support to prevent missed events during brief network or UI reconnects.
