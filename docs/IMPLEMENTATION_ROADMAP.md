# Astra 2.0 — Implementation Roadmap & Execution Plan

## 1. Phased Delivery Strategy

Astra 2.0 will be built following an incremental, vertical-slice engineering strategy. Rather than attempting a "big bang" rewrite that risks destabilizing existing working components (such as the GTK overlay and `faster-whisper`), each phase delivers self-contained, independently testable capabilities.

```
┌────────────────────────────────────────────────────────┐
│ Phase 0: Architecture, Planning & Review (Current)     │
└───────────────────────────┬────────────────────────────┘
                            │
┌───────────────────────────▼────────────────────────────┐
│ Phase 1: Astra Core & Asynchronous Event Bus           │
└───────────────────────────┬────────────────────────────┘
                            │
┌───────────────────────────▼────────────────────────────┐
│ Phase 2: Persistent Memory & Relational Database Layer │
└───────────────────────────┬────────────────────────────┘
                            │
┌───────────────────────────▼────────────────────────────┐
│ Phase 3: AI Brain, OpenAI Tool Calling & Security Gate │
└───────────────────────────┬────────────────────────────┘
                            │
┌───────────────────────────▼────────────────────────────┐
│ Phase 4: Desktop Awareness & Actuators (Hyprland/Portal)│
└───────────────────────────┬────────────────────────────┘
                            │
┌───────────────────────────▼────────────────────────────┐
│ Phase 5: Voice Pipeline, Piper TTS & Overlay Polish    │
└────────────────────────────────────────────────────────┘
```

---

## 2. Phase-by-Phase Breakdown

### Phase 0: Architecture, Planning & Review (Current)
* **Objective:** Produce comprehensive technical documentation and system blueprints.
* **Deliverables:** Complete 12-document suite in `/docs`.
* **Exit Criteria:** Architectural approval from technical leadership.

---

### Phase 1: Astra Core & Asynchronous Event Bus
* **Objective:** Establish the foundation runtime, event orchestrator, configuration, and daemon infrastructure without breaking existing v1 code.
* **Key Tasks:**
  1. Set up clean package structure: `astra.core`, `astra.events`, `astra.config`.
  2. Implement strongly-typed `AsyncEventBus` with priority queues and dead-letter error handling.
  3. Implement centralized `AstraConfig` conforming to XDG base directories.
  4. Write `systemd` user service templates (`astra-daemon.service`).
  5. Build `astra.api` FastAPI foundation with health check and loopback security token handshake.
* **Preservation Guardrail:** Keep existing `src/astra/communication/` operational until the FastAPI boundary is fully ready to replace it.
* **Verification:** Unit tests verifying event priority dispatching, concurrency, and crash recovery.

---

### Phase 2: Persistent Memory & Relational Database Layer
* **Objective:** Implement the 5-tier memory model, SQLite WAL storage, SQLAlchemy 2.0 async ORM, and hybrid FTS5 + `sqlite-vec` search.
* **Key Tasks:**
  1. Define SQLAlchemy 2.0 models (`users`, `projects`, `tasks`, `memory_facts`, `reminders`, `audit_logs`).
  2. Configure Alembic async migration environment; generate initial migration scripts.
  3. Implement FTS5 virtual table synchronization triggers.
  4. Evaluate and integrate `sqlite-vec` extension for local 384-dimensional vector embeddings.
  5. Build `MemoryService` providing CRUD and hybrid retrieval formulas.
  6. Implement background fact extraction worker (extracting facts from user sessions).
* **Verification:** Database ACID transaction tests, Alembic upgrade/downgrade validation, hybrid retrieval accuracy benchmarks.

---

### Phase 3: AI Brain, OpenAI Tool Calling & Security Gateway
* **Objective:** Replace regex intent matching with true multi-step tool-calling LLM reasoning governed by the 3-tier Security Gateway.
* **Key Tasks:**
  1. Build `BaseLLMProvider` abstraction supporting `OpenAIProvider` (primary) and `OllamaProvider` (offline fallback).
  2. Implement standard OpenAI tool calling schemas with Pydantic v2 validation.
  3. Implement `SecurityGateway`: Tier 0 (auto), Tier 1 (scoped workspace), Tier 2 (human authorization with 30s TTL and nonces).
  4. Implement Emergency Stop kill switch mechanism.
  5. Implement `AuditLogger` writing immutable records to SQLite.
* **Verification:** Security gateway bypass attack tests, invalid schema rejections, prompt injection containment tests.

---

### Phase 4: Desktop Awareness & Computer Control Actuators
* **Objective:** Provide continuous desktop context and safe system manipulation tools.
* **Key Tasks:**
  1. Build Hyprland IPC listener monitoring `.socket2.sock` for `WindowChanged` events.
  2. Implement Application Blacklist engine (redacting password managers and private browsing).
  3. Build change-triggered screen capture using XDG Desktop Portal / PipeWire and `grim` fallback.
  4. Integrate local RapidOCR / ONNX engine for on-device text parsing.
  5. Implement sandboxed tool actuators: `filesystem_tool`, `hyprland_tool`, `linux_system_tool`, `terminal_tool`, `git_tool`.
* **Verification:** Wayland portal stream tests, blacklisted app capture suppression tests, path traversal prevention tests.

---

### Phase 5: Voice Pipeline, Piper TTS & Overlay Integration
* **Objective:** Polish the multimodal desktop companion and offline voice interactions.
* **Key Tasks:**
  1. Integrate Silero VAD into audio ingestion loop for auto-endpointing.
  2. Preserve and enhance existing `faster-whisper` integration (PyAV in-memory decoding).
  3. Replace `edge-tts` with **Piper Neural TTS** running locally via ONNX Runtime and `pw-play`.
  4. Implement instant voice barge-in / audio cancellation.
  5. Connect GTK3/WebKit2 floating companion overlay (`src/astra/overlay/`) to the new FastAPI SSE and authorization endpoints.
  6. Verify "Only S" special Caelestia workspace toggling and copy-response button functionality.
* **Verification:** End-to-end voice query turnaround latency (<1200ms total), visual companion responsiveness, push-to-talk across full desktop.

---

## 3. Risk Management & Mitigation Matrix

| Risk | Impact | Probability | Mitigation Strategy |
| :--- | :--- | :--- | :--- |
| **`sqlite-vec` Platform Compatibility** | High | Low | If `sqlite-vec` pre-compiled binaries encounter architecture issues on specific Linux kernels, maintain a pure-FTS5 + Python cosine similarity fallback. |
| **Cloud API Rate Limits / Outages** | Medium | Medium | Automated fallback to local Ollama inference (`qwen2.5:3b`); graceful degradation to deterministic local commands. |
| **Wayland Portal Permissions Popup** | Medium | Low | User grants permanent screen cast session token via XDG Portal on first run; cache token in `$XDG_DATA_HOME/astra/`. |
| **LLM Tool Call Hallucinations** | High | Medium | Strict Pydantic argument parsing; invalid arguments fail deterministically without executing actuators. |
| **Voice Audio Feedback / Echo** | Medium | Low | Audio output uses `pw-play` with proper PipeWire stream roles (`speech`); active microphone ingestion silences speech playback immediately. |
