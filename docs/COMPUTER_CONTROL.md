# Astra 2.0 — Computer Control & Tool Execution

## 1. Actuator Philosophy & Least Privilege

Astra 2.0 bridges AI cognition with real-world operating system action. Unlike fragile terminal-scraping scripts, Astra implements **strictly structured, sandboxed actuators** modeled after the standard OpenAI Tool Calling format.

### Architectural Rules
1. **No Direct Shell Execution by Default:** Commands are executed via typed, deterministic Python functions. Arbitrary bash execution is confined to a dedicated, heavily audited `terminal_execute` tool subject to strict human-in-the-loop authorization.
2. **Subprocess Isolation:** Commands run with `shell=False`, explicit parameter arrays, timeouts, and sanitized environment variables.
3. **No Elevated Privileges:** Astra runs as an unprivileged user in the desktop session. It never runs `sudo` or modifies system-level configurations (`/etc`, `/boot`, `/usr`).

---

## 2. Standardized Tool Calling Schemas

Every tool exposed to the LLM Brain defines an OpenAI-compatible JSON Schema. The model generates JSON arguments matching the schema, and the Security Gateway validates them with Pydantic v2 before dispatch.

```
┌────────────────────────────────────────────────────────┐
│                   TOOL REGISTRY                        │
├────────────────────────────┬───────────────────────────┤
│ Tool Name                  │ Security Tier             │
├────────────────────────────┼───────────────────────────┤
│ filesystem_read            │ Tier 0 (Safe Read)        │
│ filesystem_write           │ Tier 1 (Workspace Modify) │
│ filesystem_delete          │ Tier 2 (Destructive)      │
│ hyprland_control           │ Tier 0 (Safe UI Control)  │
│ linux_media_control        │ Tier 0 (Safe Audio/Media) │
│ terminal_execute           │ Tier 2 (Sensitive Shell)  │
│ git_commit                 │ Tier 1 (Local Versioning) │
│ git_push                   │ Tier 2 (Remote Network)   │
│ app_launch                 │ Tier 0 (Safe Desktop)     │
└────────────────────────────┴───────────────────────────┘
```

---

## 3. Tool Specifications & Pydantic Definitions

### 3.1 Filesystem Tool (`astra.tools.filesystem`)

```python
from pydantic import BaseModel, Field
from typing import Literal, Optional

class FileReadInput(BaseModel):
    path: str = Field(description="Absolute path to file to read")
    start_line: Optional[int] = Field(default=1, description="1-based starting line")
    end_line: Optional[int] = Field(default=None, description="1-based ending line")

class FileWriteInput(BaseModel):
    path: str = Field(description="Absolute destination path")
    content: str = Field(description="Full text content to write")
    mode: Literal["overwrite", "append"] = Field(default="overwrite")

class FileDeleteInput(BaseModel):
    path: str = Field(description="Target file path to permanently delete")
    backup_first: bool = Field(default=True, description="Create recovery backup before unlinking")
```
* **Security Constraints:** Path resolution resolves all symlinks (`Path.resolve()`). Paths targeting root directories (`/`, `/etc`, `/sys`, `/dev`, `~/.ssh`, `~/.gnupg`) are rejected unconditionally. Deletes require Tier 2 user confirmation.

### 3.2 Hyprland Window Manager Tool (`astra.tools.hyprland`)

```python
class HyprlandWindowInput(BaseModel):
    action: Literal["focus", "move", "close", "toggle_float", "switch_workspace"]
    target: str = Field(description="Window address, class, or workspace name")
    coordinates: Optional[dict[str, int]] = Field(default=None, description="Target (x, y) if moving")
```
* **Actuator Implementation:** Communicates over Hyprland's UNIX command socket via `hyprctl dispatch` or Lua API. Allows focusing windows, centering dialogs, and workspace switching without shell wrappers.

### 3.3 Linux System & Media Tool (`astra.tools.system`)

```python
class SystemControlInput(BaseModel):
    subsystem: Literal["volume", "brightness", "media", "notification"]
    action: str = Field(description="Specific action, e.g. 'mute', 'set', 'play', 'pause', 'next'")
    value: Optional[str] = Field(default=None, description="Target value or level, e.g. '75%', '50'")
```
* **Actuator Implementation:**
  * Volume: `wpctl set-volume @DEFAULT_AUDIO_SINK@ <level>`
  * Brightness: `brightnessctl set <level>`
  * Media: `playerctl <action>` (MPRIS2 interface)
  * Notifications: `notify-send --app-name="Astra" <title> <message>`

### 3.4 Terminal Execution Tool (`astra.tools.terminal`)

```python
class TerminalExecuteInput(BaseModel):
    command: str = Field(description="Shell command line string to execute")
    working_directory: str = Field(description="Target directory context")
    timeout_seconds: float = Field(default=30.0, ge=1.0, le=300.0)
```
* **Sandboxing & Protections:**
  * **Always Tier 2:** Requires explicit user approval token.
  * **Sanitized Environment:** Strips sensitive environment variables (`ASTRA_API_KEY`, `OPENAI_API_KEY`, `AWS_SECRET_ACCESS_KEY`, `TOKEN`).
  * **Process Tree Tracking:** Spawns via `subprocess.Popen` in a new process group (`start_new_session=True`). Allows instant recursive termination on timeout or Emergency Stop.

### 3.5 Git Version Control Tool (`astra.tools.git`)

```python
class GitControlInput(BaseModel):
    repo_path: str = Field(description="Local path to git repository")
    action: Literal["status", "diff", "add", "commit", "push"]
    message: Optional[str] = Field(default=None, description="Commit message if committing")
    remote: Optional[str] = Field(default="origin", description="Remote name for push")
    branch: Optional[str] = Field(default=None, description="Branch name")
```
* **Security Constraints:** `status` and `diff` are Tier 0 (auto-approved). `commit` is Tier 1 (safe local). `push` is Tier 2 (network egress altering remote states).

---

## 3.6 Desktop Orchestrator (Phase 4)

Semantic (AT-SPI) and visual control are composed by the Phase 4 orchestrator rather than called directly by the model. See [COMPUTER_CONTROL_ORCHESTRATOR.md](COMPUTER_CONTROL_ORCHESTRATOR.md) for the execution context, `StepSpec` contract, the AT-SPI → visual → clarification selection policy, action execution and coordinate re-validation, the verified/failed/uncertain verification contract, step event semantics, the bounded AT-SPI guard, and the advisory-only deadline limitation of AT-SPI calls.

---

## 4. Emergency Stop Mechanism

To ensure absolute safety during multi-step autonomous execution, Astra 2.0 provides an **Emergency Stop (Kill Switch)**:
* **Trigger Methods:**
  1. Desktop Hotkey: `Ctrl + Shift + Escape` or `Right Ctrl + Escape`.
  2. Overlay UI: Prominent red Stop button in the companion header.
  3. REST API: `POST /api/v2/security/emergency_stop`.
* **Execution Flow:**
  1. Emits `EmergencyStopTriggered` on the high-priority channel of the internal Event Bus.
  2. The Tool Runner immediately sends `SIGTERM` followed by `SIGKILL` to all tracked child processes and active subshells.
  3. All pending Tier 2 security challenges are immediately revoked and marked `aborted`.
  4. The Brain reasoning loop is cancelled, and active voice playback is silenced.
  5. An incident record is written to `audit_logs` detailing the emergency stop timestamp and cancelled tasks.
