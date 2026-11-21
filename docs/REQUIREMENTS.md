# Astra 2.0 — Requirements Specification

## 1. Functional Requirements

### 1.1 Conversational & Multi-Turn Reasoning
* **FR-1.1:** The system shall maintain multi-turn conversational context with sliding window history and memory summarization.
* **FR-1.2:** The system shall leverage an abstract AI Provider interface supporting OpenAI models as primary, and local Ollama models as an optional offline fallback.
* **FR-1.3:** Model identities, endpoints, and token limits shall be completely configurable via environment variables and configuration files; no model names shall be hardcoded into core business logic.
* **FR-1.4:** The system shall support autonomous tool calling (function calling) based on the standard OpenAI tool schema.

### 1.2 Five-Tier Persistent Memory
* **FR-2.1 (Profile Memory):** The system shall store stable user attributes, preferences, identities, and developer traits.
* **FR-2.2 (Working Memory):** The system shall maintain short-lived scratchpad data, immediate conversational turns, and active application context.
* **FR-2.3 (Project Memory):** The system shall track structured projects, milestones, tasks, dependencies, git repository associations, and recent blockers.
* **FR-2.4 (Long-Term Memory):** The system shall automatically extract semantic facts from conversations, indexing them for keyword retrieval (SQLite FTS5) and vector similarity (`sqlite-vec`).
* **FR-2.5 (Execution Memory & Audit):** The system shall record an append-only, tamper-evident log of all tool executions, arguments, security approvals, and status codes.

### 1.3 Desktop & Screen Awareness
* **FR-3.1:** The system shall continuously monitor the active Wayland window class, title, and workspace via Hyprland IPC socket subscriptions.
* **FR-3.2:** The system shall implement change-triggered screen capture using the XDG Desktop Portal ScreenCast API (PipeWire stream) or native Wayland capture tools (`grim`).
* **FR-3.3:** The system shall perform on-device Optical Character Recognition (OCR) locally to extract readable text from active windows without sending raw frames to cloud providers.
* **FR-3.4:** The system shall only dispatch image crops to cloud vision models upon explicit user queries requiring visual interpretation (e.g., charts, layout, diagrams).
* **FR-3.5:** The system shall enforce an active application blacklist (e.g., password managers, private browsing) that immediately halts screen inspection and memory capture.

### 1.4 Voice Interaction Pipeline
* **FR-4.1:** The system shall ingest microphone audio via PipeWire with low latency using Push-to-Talk (Hold Right Ctrl) and optional Voice Activity Detection (Silero VAD).
* **FR-4.2:** The system shall perform local Speech-to-Text (STT) using `faster-whisper` (CTranslate2, in-memory PyAV stream decoding) without external subprocess spawning.
* **FR-4.3:** The system shall generate local neural speech using Piper TTS, outputting directly to PipeWire via `pw-play`.
* **FR-4.4:** The system shall support instant audio barge-in: initiating voice input or hotkey press shall immediately cancel active speech playback.

### 1.5 Computer Control & Security Gateway
* **FR-5.1:** The system shall provide sandboxed tool actuators for filesystem operations, Hyprland window movement, desktop notifications, volume/media adjustments, and terminal commands.
* **FR-5.2:** All tool calls shall be routed through a Security Gateway enforcing three permission tiers:
  * **Tier 0:** Safe read-only actions (auto-approved).
  * **Tier 1:** Scoped workspace modifications (auto-approved within allowed directories).
  * **Tier 2:** Sensitive, destructive, or network actions (requires explicit user confirmation).
* **FR-5.3:** Tier 2 actions shall issue an authorization challenge with a unique nonce and a 30-second Time-To-Live (TTL).
* **FR-5.4:** The system shall provide an Emergency Stop mechanism that immediately revokes all pending challenges and terminates executing sub-processes.

### 1.6 Proactive Reminders & Daily Briefings
* **FR-6.1:** The system shall run an internal async scheduler capable of triggering one-time and recurring cron-based reminders.
* **FR-6.2:** The system shall synthesize a daily morning briefing combining uncompleted project tasks, calendar alerts, and pending reminders.

---

## 2. Non-Functional Requirements & Performance Budgets

### 2.1 Resource Consumption (Background Daemon)
* **NFR-1.1 (Idle RAM):** When idle (no active inference or voice recording), `astra-daemon` shall consume no more than **200 MB RSS**.
* **NFR-1.2 (Active Peak RAM):** During active local STT transcription or Piper TTS synthesis, total process memory shall not exceed **1.2 GB RSS**.
* **NFR-1.3 (Idle CPU):** When monitoring desktop state and awaiting hotkeys, the daemon shall consume less than **1.0% of a single CPU core**.

### 2.2 Latency Budgets
* **NFR-2.1 (VAD & Endpointing):** Silero VAD shall detect end-of-speech within **150 ms** of silence.
* **NFR-2.2 (Offline STT):** `faster-whisper` (`base.en` on modern x86_64 CPU) shall transcribe a 3-second audio segment in under **400 ms**.
* **NFR-2.3 (Local TTS First-Chunk Latency):** Piper TTS shall produce the first playable audio chunk within **250 ms** of text completion.
* **NFR-2.4 (Tool Execution Overhead):** The internal Event Bus and Security Gateway evaluation overhead shall add less than **15 ms** to any tool dispatch.
* **NFR-2.5 (Screen Capture & Local OCR):** Change-triggered frame grab and local OCR text extraction shall complete in under **500 ms**.

### 2.3 Reliability & Failure Recovery
* **NFR-3.1 (Crash Isolation):** A crash in the voice pipeline, screen capture, or an individual tool execution shall not crash `astra-daemon`.
* **NFR-3.2 (systemd Auto-Restart):** If `astra-daemon` terminates unexpectedly, systemd shall restart it within **2 seconds** with exponential backoff on persistent crash loops.
* **NFR-3.3 (State Rehydration):** Upon daemon restart, the system shall recover active project context and scheduled reminders from SQLite within **500 ms**.

---

## 3. Linux Desktop Portability & Standards

* **XDG Base Directory Compliance:**
  * Configuration: `$XDG_CONFIG_HOME/astra/` (default `~/.config/astra/`)
  * Data & SQLite Database: `$XDG_DATA_HOME/astra/` (default `~/.local/share/astra/`)
  * State & Logs: `$XDG_STATE_HOME/astra/` (default `~/.local/state/astra/`)
  * Runtime Sockets & Temporary Buffers: `$XDG_RUNTIME_DIR/astra/` (default `/run/user/$UID/astra/`)
* **Display Server & Window Management:**
  * Target environment: **Wayland** (primary) with support for **Hyprland** via its native UNIX IPC socket.
* **Audio & Multimedia Architecture:**
  * Target pipeline: **PipeWire** native protocols for both audio stream capture/playback and video portal frame streaming.
* **Service Management:**
  * Managed exclusively via **systemd user units** (`systemctl --user`), requiring zero root privileges.

---

## 4. Security & Privacy Guarantees

* **SP-1 (Zero Secret Leakage):** System credentials, API keys, and environment variables shall never be passed into LLM conversational prompts, logs, or unredacted tool arguments.
* **SP-2 (Loopback Network Binding):** The external FastAPI service shall bind strictly to `127.0.0.1` or a UNIX domain socket with `0600` permissions. No external network interfaces shall be exposed.
* **SP-3 (Ephemeral Vision Storage):** Raw screen capture buffers shall exist exclusively in memory (RAM). Screenshots shall never be persisted to disk unless explicitly commanded by the user for a specific file export.
* **SP-4 (Anti-Replay Tokens):** Authorization challenge tokens shall be single-use UUIDs tied to an exact cryptographic hash of the tool name and serialized parameters.
