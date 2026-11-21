# Astra 2.0 — Security, Privacy & Safety Architecture

## 1. Threat Model & Adversarial Vectors

As an assistant capable of interacting with the operating system, Astra 2.0 operates in an adversarial environment where malicious prompts, contaminated web pages, or compromised repositories could attempt to hijack the LLM to execute unintended computer actions.

```
┌────────────────────────────────────────────────────────┐
│                   ATTACK VECTORS                       │
├──────────────────────────┬─────────────────────────────┤
│ Prompt Injection         │ Malicious web/OCR content   │
│                          │ attempting to hijack LLM    │
├──────────────────────────┼─────────────────────────────┤
│ Directory Traversal      │ Attempts to read/write/delete│
│                          │ outside allowed workspace   │
├──────────────────────────┼─────────────────────────────┤
│ Replay Attacks           │ Re-using an old user        │
│                          │ approval token for new task │
├──────────────────────────┼─────────────────────────────┤
│ Environment Leakage      │ Leaking API keys/tokens to  │
│                          │ subprocesses or LLM context │
└──────────────────────────┴─────────────────────────────┘
```

---

## 2. The Three Security Tiers

Every capability tool registered in Astra 2.0 is assigned a non-negotiable security tier enforced by the **Security Gateway**:

```
┌────────────────────────────────────────────────────────┐
│                    SECURITY TIERS                      │
├─────────┬──────────────────────┬───────────────────────┤
│ Tier 0  │ Unrestricted Read    │ Auto-approved by      │
│         │ & Ambient Operations │ Policy Engine         │
├─────────┼──────────────────────┼───────────────────────┤
│ Tier 1  │ Local Workspace      │ Auto-approved within  │
│         │ Modifications        │ Scoped Paths Only     │
├─────────┼──────────────────────┼───────────────────────┤
│ Tier 2  │ Destructive, Remote, │ Strict Human Approval │
│         │ or Shell Operations  │ Required with Nonce   │
└─────────┴──────────────────────┴───────────────────────┘
```

### 2.1 Tier 0: Unrestricted & Ambient Operations
* **Scope:** Non-destructive operations that read safe desktop states.
* **Included Tools:** `hyprland_focus`, `linux_volume`, `linux_media`, `linux_notify`, `filesystem_read` (on user-specified files), `git_status`, `git_diff`.
* **Enforcement:** Parameter validation only; no human confirmation required.

### 2.2 Tier 1: Local Workspace Modifications
* **Scope:** Modifying files or local repository states within approved project directories.
* **Included Tools:** `filesystem_write` (within whitelist), `git_commit` (local branch).
* **Enforcement:** Enforces directory path boundaries. If a path resolves outside the active project root, it is escalated to Tier 2.

### 2.3 Tier 2: Sensitive, Destructive & Shell Operations
* **Scope:** Irreversible file deletion, arbitrary shell/terminal execution, network git push, package installation, or modifying system configurations.
* **Included Tools:** `filesystem_delete`, `terminal_execute`, `git_push`.
* **Enforcement:** Generates a cryptographic `challenge_id` with a 30-second TTL. The action is suspended until explicit out-of-band user approval is received.

---

## 3. Human-in-the-Loop Challenge Protocol

```
[Brain requests Tier 2 Tool Call (e.g. filesystem_delete)]
                        │
                        ▼
            [Security Gateway Intercepts]
                        │
                        ├── 1. Generate challenge_id (UUID4)
                        ├── 2. Generate single-use nonce
                        ├── 3. Set expires_at = now() + 30s
                        ├── 4. Store suspended asyncio.Future
                        │
                        ▼
   [Publish SecurityChallengeIssued on Internal Event Bus]
                        │
            ┌───────────┴───────────┐
            ▼                       ▼
[Wayland Floating Companion]    [Desktop Notification (notify-send)]
Displays modal dialog with      Displays notification with
exact tool parameters & buttons: [Approve] / [Deny] actions
[Authorize] / [Reject]
            │                       │
            └───────────┬───────────┘
                        ▼
            [User Clicks "Authorize"]
                        │
                        ├── Matches challenge_id and valid nonce
                        ├── Verifies timestamp < expires_at
                        │
                        ▼
          [Future.set_result(approved=True)]
                        │
                        ▼
          [Tool Executed in Sandboxed Actuator]
                        │
                        ▼
          [Record Event & Signature in AuditLog]
```

### 3.1 Challenge Invalidation Rules
1. **TTL Expiration:** If the user does not respond within 30 seconds, the challenge expires automatically and the execution returns an authorization error.
2. **Single-Use Replay Protection:** A nonce can only be redeemed once. Re-submitting an approved challenge token fails immediately.
3. **Parameter Mutation Tamper-Check:** If the tool arguments are altered between challenge issuance and redemption, the challenge is invalidated.

---

## 4. Path Whitelisting & Directory Jail

Filesystem tools (`filesystem_read`, `filesystem_write`, `filesystem_delete`) validate all targets using Python's `Path.resolve()` to eliminate directory traversal attacks (`../../`):

```python
FORBIDDEN_PREFIXES = [
    Path("/"),
    Path("/etc"),
    Path("/boot"),
    Path("/usr"),
    Path("/bin"),
    Path("/sbin"),
    Path("/dev"),
    Path("/proc"),
    Path("/sys"),
    Path.home() / ".ssh",
    Path.home() / ".gnupg",
    Path.home() / ".config/hypr",  # Protected compositor config
]

def validate_safe_path(target_path: Path, allowed_roots: list[Path]) -> bool:
    resolved = target_path.resolve()
    # 1. Reject forbidden roots
    for forbidden in FORBIDDEN_PREFIXES:
        if resolved == forbidden or forbidden in resolved.parents:
            return False
    # 2. Verify target belongs to an active project root or approved download directory
    return any(root in resolved.parents or resolved == root for root in allowed_roots)
```

---

## 5. Emergency Stop Mechanism

* **Global Kill Switch:** An immediate system override available via hardware shortcut (`Right Ctrl + Escape`), overlay button, or CLI (`astra kill`).
* **Instant Action:**
  1. Broadcasts `EmergencyStopTriggered` at `CRITICAL` priority.
  2. All running child processes spawned by `terminal_execute` are terminated recursively with `SIGKILL`.
  3. All pending Tier 2 security futures are rejected.
  4. The LLM conversational loop is halted immediately.

---

## 6. Immutable Security Audit Logging

Every capability execution is appended to the SQLite `audit_logs` table.
* **Fields:** `timestamp`, `tool_name`, `action_type`, `security_tier`, `parameters_redacted`, `approved_by` (`policy_auto` / `human_confirm`), `execution_time_ms`, `execution_status`.
* **Redaction Policy:** Sensitive tokens matching patterns for API keys, bearer tokens, or password arguments are hashed or masked with `***REDACTED***` before writing to the database.
* **Tamper Evidence:** Audit logs cannot be updated or deleted through standard assistant tools. The database foreign key and trigger constraints prevent automated pruning without administrative CLI access.
