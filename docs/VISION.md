# Astra 2.0 — Product Vision & Strategic Charter

## 1. Executive Summary

Astra is a Linux-native personal artificial intelligence operating assistant. Rather than functioning as a transient, browser-bound conversational chatbot or a remote SaaS utility, Astra serves as a persistent, ambient cognitive layer positioned directly between the user and the Linux desktop environment. 

Astra 2.0 unifies:
- **Persistent Personal Memory:** Multi-tier, cross-session recall of user preferences, active projects, technical context, and historical actions.
- **Project & Task Management:** Native tracking of development initiatives, blockers, execution states, and automated progress logging.
- **Continuous Local Desktop Awareness:** Non-intrusive monitoring of active workspaces, window contexts, and change-triggered screen comprehension.
- **Natural Voice Interaction:** Low-latency, privacy-first offline speech-to-text (STT) and neural text-to-speech (TTS) integrated directly into the PipeWire audio subsystem.
- **Controlled Computer Interaction:** An autonomous, multi-step tool-calling engine governed by a robust, non-bypassable Security Gateway requiring explicit human authorization for sensitive operations.
- **Background Daemon Architecture:** A robust systemd user service operating continuously in the user session, decoupled from ephemeral frontends.

---

## 2. Core Architectural Tenets

Astra 2.0 is built on six foundational engineering tenets:

### Tenet I: Local Memory as the Single Source of Truth
The user's local SQLite database holds the complete state of Astra's identity, memory, projects, and security audit logs. External cloud models are ephemeral stateless reasoning engines; they are supplied with retrieved context and tool definitions, but they never hold canonical state.

### Tenet II: Reliability Over Cleverness
Predictable, deterministic execution takes precedence over unconstrained generative behavior. Workflows that can be modeled as deterministic state machines or scoped tools must never be left to unguided LLM hallucinations.

### Tenet III: Non-Bypassable Security & User Sovereignty
The LLM is fundamentally untrusted with direct operating system access. Every interaction with the host environment (filesystem, network, process tree, window manager) passes through a mediating Security Gateway. Destructive, irreversible, or sensitive actions strictly demand explicit, timed, out-of-band human authorization.

### Tenet IV: Linux-Native Excellence
Astra is tailored specifically for the modern Linux desktop ecosystem. It embraces standard technologies: **Wayland**, **Hyprland IPC**, **PipeWire audio and video graphs**, **XDG Desktop Portals**, **systemd user units**, and the **XDG Base Directory Specification**.

### Tenet V: Decoupled Modularity & Event-Driven Architecture
Internal subsystems do not tightly couple to each other or to external web frameworks. A high-throughput, asynchronous internal event bus coordinates perception, cognition, storage, and actuators, allowing individual components to crash, recover, or be swapped without degrading system integrity.

### Tenet VI: Ephemeral Screen Awareness & Privacy by Design
Visual perception must never result in uncurated screen recordings or involuntary data leakage. Screen context is ephemeral, change-triggered, processed locally via on-device OCR, and strictly shielded by application blacklists (e.g., password managers, private sessions).

---

## 3. User Personas & Real-World Use Cases

### Persona 1: The Linux Systems & Software Engineer
* **Profile:** Works within terminal emulators (`kitty`, `alacritty`), IDEs (`VS Code`, `Neovim`), and Wayland compositors (`Hyprland`). Manages complex multi-repository projects, system packages, and containers.
* **Use Case — Continuous Context Resumption:**
  * The user switches to a project workspace. Astra observes the active git repository and window title, retrieves the last recorded task status from Project Memory, and proactively provides a one-sentence catch-up: *"You were debugging the database connection pool in `src/db.rs`; tests failed on line 142."*
* **Use Case — Autonomous Code Search & Tool Invocation:**
  * The user asks: *"Check why the build failed and run the unit tests."* Astra inspects recent terminal output, invokes git status, runs `cargo test`, detects the failing assertion, and formats an exact diff proposal.

### Persona 2: The Focused Power User & Researcher
* **Profile:** Constantly synthesizes information across browser tabs, PDF documents, and note-taking apps. Needs rapid transcription, summarization, and daily agenda alignment.
* **Use Case — Ambient Daily Briefing:**
  * At system boot or at 08:30, Astra schedules a brief audio summary via Piper TTS: upcoming reminders, high-priority project tasks, and notifications received while away.
* **Use Case — Instant Voice Query with Desktop Context:**
  * The user holds `Right Ctrl` while looking at a technical document: *"Summarize the architecture diagram on my screen."* Astra extracts the active window coordinates, performs local OCR, identifies diagram labels, and provides an audio explanation.

---

## 4. Operational Model

Astra 2.0 operates as a dual-layer system:

```
┌─────────────────────────────────────────────────────────────┐
│                      EPHEMERAL CLIENTS                      │
│   Wayland Companion Overlay  │  CLI Tool  │  Web Dashboard  │
└──────────────────────────────┬──────────────────────────────┘
                               │ Local IPC / HTTP / SSE
┌──────────────────────────────▼──────────────────────────────┐
│                    ASTRA BACKGROUND DAEMON                  │
│                     (systemd user unit)                     │
│                                                             │
│  ┌────────────────────┐            ┌─────────────────────┐  │
│  │   FastAPI Gateway  │            │  Internal Event Bus │  │
│  └─────────┬──────────┘            └──────────▲──────────┘  │
│            │                                  │             │
│  ┌─────────▼──────────────────────────────────┴──────────┐  │
│  │                 INDEPENDENT CORE SERVICES             │  │
│  │   Memory Engine  │  Reasoning  │  Screen  │  Voice    │  │
│  └───────────────────────────────────────────────────────┘  │
└─────────────────────────────────────────────────────────────┘
```

1. **Astra Core Daemon (`astra-daemon`):**
   * Managed via `systemctl --user start astra-daemon.service`.
   * Houses the internal Event Bus, SQLite/SQLAlchemy memory engine, desktop watchers, voice processing pipeline, and tool executor.
   * Exposes an external service boundary via FastAPI bound exclusively to loopback (`127.0.0.1`) or a local Unix domain socket.
2. **Ephemeral Interfaces:**
   * **Companion Overlay (`astra-overlay`):** A lightweight GTK3/WebKit2 transparent Wayland overlay adhering to Hyprland layout rules, handling Push-to-Talk, animated state displays, and interactive authorization dialogs.
   * **Command-Line Interface (`astra`):** Direct scriptable CLI for headless workflows, query execution, and configuration management.

---

## 5. Non-Goals (Explicit Boundaries)

To maintain focus and engineering discipline, Astra 2.0 explicitly excludes:
1. **Training a Frontier Foundation Model:** Astra will not train custom LLMs. It uses optimized API-based cloud reasoning (OpenAI) with local open-weight inference (Ollama) as a fallback.
2. **Unrestricted Kernel or Root Automation:** Astra will not operate as `root` or run arbitrary `sudo` commands without explicit user presence and interactive terminal credential handling.
3. **Cloud SaaS Dependency:** Astra will not require an account on an Astra-hosted central server. All telemetry, memory, and operational data remain strictly on the user's local machine.
4. **General Operating System Replacement:** Astra acts as an assistant within existing desktop environments; it does not replace the compositor, shell, or core system utilities.
