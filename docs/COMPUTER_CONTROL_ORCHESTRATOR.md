# Astra 2.0 — Computer-Control Orchestrator (Phase 4)

Status: **M2 complete** (data model, tool selection, action execution,
verification). Recovery, approvals, planning and the LLM-facing tool surface are
scheduled for later milestones and are **not** implemented yet.

---

## 1. Why an orchestrator

Phases 1–3 are implemented and independently tested, but only Phase 1's raw
input actuator (`screen_control`) and a read-only `screen_inspect` are reachable
from the reasoning engine. Consequences before Phase 4:

* the model had to click **blind coordinates** with no frame proof and no
  verification;
* AT-SPI (`AccessibilityController`) and visual localisation
  (`VisualController`) had no runtime consumer;
* nothing tracked steps, progress, deadlines, retries or cancellation.

The orchestrator is a **composition layer only**. It owns no subprocess, no
screenshot call and no input device — it calls the existing Phase 1–3
implementations.

```
ComputerControlOrchestrator            (M2+)
  ├─ TaskExecutionContext   (M1)  state, deadline, cancellation, action log
  ├─ ActionPlanner          (M4)  objective → StepSpec[]
  ├─ ToolSelector           (M1)  AT-SPI → vision → clarification
  ├─ AtspiGuard             (M2)  bounded, deadline-aware, circuit-broken AT-SPI
  ├─ ActionExecutor         (M2)  semantic invoke / visual click / keyboard
  ├─ ActionVerifier         (M2)  declared expectation → evidence
  ├─ RecoveryManager        (M3)  retry / re-observe / switch strategy
  └─ PermissionManager      (M3)  consequence → SecurityGateway tier
```

Reused, unmodified: `AccessibilityController`, `VisualController`,
`ScreenCaptureEngine`, `ScreenControlActuator`, `HyprlandIPC`, `SecurityGateway`,
`EmergencyStopManager`, `AsyncEventBus`, `PrivacyGuard`.

---

## 2. M1 components

### `TaskExecutionContext` (`src/astra/computer_control/orchestrator/context.py`)

| Field | Purpose |
|---|---|
| `task_id` | `dt-<hex>`, stable id for logs/events |
| `objective` | the user/agent goal in words |
| `timeout_seconds` | clamped to 1–600 s; `deadline`, `remaining_seconds()`, `is_expired` |
| `cancel_event` / `cancel_reason` | cooperative cancellation, `TaskCancelled` on `raise_if_stopped()` |
| `steps`, `step_index`, `current_step` | plan + progress (`pending → running → complete`) |
| `observations` | bounded (12) structured snapshots of what was seen |
| `window_identity`, `frame_hash` | what the plan is grounded in; `frame_is_current(hash)` |
| `action_log` | `ActionLogEntry` per attempt: strategy, status, verified, duration, detail |

`to_dict()` is the single serialisation used for tool output and telemetry.

### `StepSpec`

Frozen dataclass: `verb` (from a fixed set: click, set_text, type_text, key,
focus, scroll, open_app, wait), `target` (semantic description), `value`,
optional `role`/`app`/`window` hints, verification contract
(`expect` + `expect_text`), and `allow_semantic` / `allow_vision` permissions.
M2 adds `amount` (optional int) for the verbs that take a count: scroll steps,
`key` repeats and wait seconds; `None` means the verb's default.

**It deliberately has no coordinate fields.** Coordinates only exist as evidence
produced by `VisualController.locate` inside a selection, paired with
`frame.frame_hash`, so a later executor can reject stale ones. A planner (or an
LLM) cannot author a coordinate.

### `ToolSelector`

Deterministic policy per step:

1. **AT-SPI** — `find(role, name, app, window, require_action=True, limit=5)`.
   * zero matches → miss; **more than one match → ambiguous, never selected**;
   * the single match must be actionable (has actions, `states.enabled` not
     false);
   * it is then re-resolved through `element_info()`, which re-walks the
     `ElementRef` path and re-checks role/name — a changed UI becomes
     `stale_element` instead of a wrong click.
2. **Vision** — `VisualController.locate(...)`. Accepted only when
   `status == "success"`, `requires_clarification` is false and `best` exists
   with desktop coordinates. A controller that flags ambiguity is never
   overridden by its own "best" candidate.
3. **Clarification** — nothing is selected; the result explains why
   (`attempts[]` carries every reason: `no_match`, `ambiguous_matches`,
   `not_actionable`, `stale_element`, `unavailable`, `timeout`,
   `requires_clarification`, `no_candidate`, `not_found`).

`SelectionResult` reports `strategy`, `status` (`selected` /
`needs_clarification` / `not_found`), `element_ref`, `element`, `visual` evidence
and `frame_hash`.

### Task-step events (`src/astra/events/events.py`)

Additive only; existing `TaskCreated`/`TaskCompleted`/`TaskFailed` are untouched.

* `TaskStepStarted(task_id, step_index, verb, target, strategy)`
* `TaskStepExecuted(...)` — M2 (see §3.1), the actuation fact
* `TaskStepVerified(...)` — M2 (see §3.1), positive verification evidence
* `TaskStepCompleted(...)` — **deprecated** in M2; kept for imports, never emitted
* `TaskStepFailed(task_id, step_index, verb, target, strategy, reason, message, retryable)`

Emission rules live in `orchestrator/telemetry.py`; see §3.1.

---

## 3. M2 components

### `ActionExecutor` (`orchestrator/execution.py`)

`execute(step, context=None, selection=None) -> ExecutionResult` performs **at
most one dispatched action** and reports what happened. The result is explicit
about the difference between "input was sent" and "the step worked":

| Field | Meaning |
|---|---|
| `status` | `executed` / `rejected` / `error` / `cancelled` |
| `dispatched` | input was actually sent to the desktop |
| `ok` | the actuator/controller accepted it |
| `reason`, `message` | machine + human explanation (`stale_element`, `not_actionable`, `stale_selection`, `window_changed`, ...) |
| `element_ref`, `frame_hash`, `monitor` | the evidence the action was grounded in, handed to the verifier |
| `detail` | attempts, role/name, confidence, `relocalised`, `window_before`, actuator payload |

`should_verify` is true only when the action was dispatched **and** accepted;
the executor never claims step success.

**Semantic path.** The `ElementRef` from the selection is re-resolved through
`AccessibilityController.element_info()` immediately before acting, so the
selector's snapshot is never trusted for dispatch. `stale_element` rejects the
step; actionability is re-checked on the fresh information (actions present,
`states.enabled`, `states.visible`, `states.editable` for text verbs). Click →
`invoke()`, text verbs → `set_text()` or `focus()`+`type_text`, focus →
`focus()`, key/scroll → `focus()` then the actuator. The controller remains the
only component that judges reference validity.

**Visual path.** Coordinates are used only when all of these hold:

1. the selection carries `best.desktop` from `VisualController.locate`;
2. it carries a `frame_hash`, and that frame is not older than
   `max_visual_age` (1.5 s, measured from the frame timestamp with the selection
   time as the fallback anchor);
3. if the task pinned a frame, the selection's frame is that frame;
4. the point falls inside the monitor's logical geometry
   (`MonitorGeometry.contains`);
5. the frame's window class/title still match the active window from
   `HyprlandIPC`, and `step.window` (if given) is still the active window.

Any failure triggers **one** vision-only re-localisation (switching strategy is
M3 recovery) and re-validates. If that also fails, the step is rejected and
nothing is sent. A coordinate that is stale, unverifiable (no timestamp) or
outside the monitor is never replaced by a guess. Visual `set_text` is
click → `ctrl+a` → `type_text`; visual `scroll` moves the pointer to the target
without clicking.

`open_app` uses the existing `AppLauncherActuator` (`app_launch`), and `wait`
sleeps for `amount` (or numeric `value`) seconds. Tasks are checked for
cancellation before selection and again before dispatch.

### `ActionVerifier` (`orchestrator/verification.py`)

`verify(step, execution, context=None) -> VerificationResult` with
`outcome ∈ {verified, failed, uncertain}`:

| Expectation | Check | Evidence source |
|---|---|---|
| `any_change` / `screen_changed` | `VisualController.verify_change(before_hash, expected_change=True)` | one capture inside the controller |
| `window_changed` | active window identity before vs after (`window_before` recorded by the executor) | `HyprlandIPC` |
| `text_present` | accessibility read-back (only when `detail.verified is True`), then `get_text`, then OCR of one fresh frame | `detail.text` **+** `detail.verified` → `get_text` → `capture_now(force_ocr=True)` |
| `element_state` | re-read states; `expect_text` names the state to require (`checked`, …) | `element_info` |
| `element_gone` | `element_info` answers `stale_element` | `element_info` |
| `none` | trivially satisfied, declared | — |
| `wait` + `any_change` | the timer elapsed, no capture | — |

Rules: a missing dependency, failed capture or unreadable comparison is
**uncertain**, never success; `verify_change` reporting no visible change is
**failed**; an execution that was not dispatched is **failed**
(`not_dispatched`); captures are never duplicated — at most the one taken by
`verify_change` or the one OCR fallback frame.

`AccessibilityController._set_text` echoes the requested text with
`verified: None` when the widget exposes no `Text` interface, so `detail.text`
alone is never evidence: the read-back is trusted only when its `verified` field
is exactly `True`, otherwise verification continues to `get_text` and then OCR.

`any_change`/`screen_changed` uses `execution.frame_hash` and falls back to the
frame the task pinned (`context.frame_hash`) before acting, so a semantic action
can still be verified against a pre-action screenshot. `element_state` is only
**verified** from an explicitly reported state: an empty or unrelated state map
is **uncertain** (`no_state_data`), never inferred as "enabled".

### 3.1 Event semantics (`orchestrator/telemetry.py`)

`publish_step_outcome(bus, context, step, execution, verification)` is the only
place that decides what an outcome means, and it also records the
`ActionLogEntry`:

* `TaskStepExecuted` — emitted when `execution.dispatched` (accepted **or**
  refused after dispatch), carrying `status`, `ok`, `reason`.
* `TaskStepVerified` — emitted **only** when the verifier returned positive
  evidence; carries `expectation`, `outcome`, `method`, `evidence`. A step with
  `expect="none"` checked nothing, so it emits neither `TaskStepVerified` nor
  `TaskStepFailed` (`VerificationResult.counts_as_verified` is false for it).
* `TaskStepFailed` — emitted whenever the step did not end verified (rejected,
  cancelled, actuator error, failed or uncertain verification).
* `TaskStepCompleted` — deprecated, never emitted, so "executed" cannot be read
  as "the goal was reached".

`publish_step_started(bus, context)` emits `TaskStepStarted`. Publishing is
best-effort: a bus error is logged and never breaks the task.

### 3.2 AT-SPI limits (`orchestrator/atspi_guard.py`)

`AtspiGuard` bounds and stabilises accessibility calls:

* **bounded concurrency** (default 2): the slot is released by the task's
done-callback, so a timed-out call keeps its slot until its worker really
returns — the guard's `outstanding` counter shows orphaned work;
* **bounded acquire** (default 0.25 s): no free slot returns `busy` instead of
queueing another blocked call. Both deadlines must be strictly positive: zero
is rejected with `ValueError` at construction, because `wait_for(coro, 0)`
cancels before the semaphore is tried (every call would be `busy`) and a zero
operation deadline would time out every admitted call while holding its slot;
* **circuit breaker**: after 5 consecutive timeouts/errors the guard reports
`unavailable` for 15 s (`circuit_open`), so callers fall back to vision;
* **deadline**: default 5 s, still **advisory** (see §4).

`ToolSelector(guard=...)` and the executor/verifier route every accessibility
call through it and report `busy` / `unavailable` / `timeout` in their attempts
and reasons.

---

## 4. Cancellation limitation (explicit)

AT-SPI calls in `AccessibilityController` run via `asyncio.to_thread`. Wrapping
such an awaitable in `asyncio.wait_for` only stops the orchestrator from
**waiting**; it cannot abort the worker thread executing the pyatspi/D-Bus call,
and Python offers no supported way to kill a running thread.

Therefore:

* `ToolSelector.atspi_timeout` (default 5 s) is an **advisory deadline**: on
  expiry the attempt is recorded as `timeout` and the selector falls back to
  vision;
* the orphaned worker may still finish later, and its result is discarded;
* **no hard cancellation of AT-SPI is provided or claimed**;
* task-level cancellation (`TaskExecutionContext.cancel_event`) is cooperative:
  it is checked between steps (and inside long loops in M2/M3), not inside a
  blocked D-Bus call.

Mitigations implemented in M2: `AtspiGuard` bounds how many calls may be in
flight, refuses to queue behind a wedged bus, and trips a circuit breaker after
repeated failures (§3.2). A `timeout` is treated as a strategy failure, not a
retry storm. None of this cancels a worker thread, and the guard's slot
accounting deliberately keeps an abandoned call visible.

---

## 5. Testing

`tests/test_computer_control_orchestrator.py` (34 tests, fakes only — no AT-SPI
session, screenshot or input injection):

* semantic selection, action filter, `ElementRef` re-resolution;
* ambiguity (AT-SPI multi-match) → vision, and → clarification without vision;
* non-actionable / disabled element → vision;
* stale element → vision with the staleness reason preserved;
* accessibility unavailable and advisory timeout → vision, without waiting;
* low visual confidence and controller-flagged ambiguity never selected;
* both strategies failing → `not_found`, no coordinates;
* no coordinates reachable from a semantic selection or from `StepSpec`;
* context identity, clamping, expiry, cancellation, bounded observations, frame
  identity, action log, serialisation;
* task-step events serialise and existing task events are unchanged.

`tests/test_computer_control_execution.py` (48 tests, fakes only):

* semantic click / set_text / type_text / key / scroll / wait / open_app, and
  the pre-actuation re-resolution of the element;
* stale `ElementRef`, disabled element and non-actionable element → rejected
  without invoking anything;
* visual click with validated coordinates, double-click flag, visual set_text
  (click → `ctrl+a` → type) and visual scroll (pointer move, no click);
* stale frame → rejected **and** stale frame → one successful re-localisation;
* window identity mismatch, frame that does not match the task's pinned frame,
  missing frame timestamp, coordinate outside the monitor → rejected, no click;
* clarified / missing target → rejected, no click (no blind coordinates);
* actuator error → `error` with `dispatched=True, ok=False`;
* cancelled task → nothing dispatched;
* verification: screen change verified / failed / uncertain (capture failure,
  missing baseline frame, task-pinned baseline), text via a read-back marked
  `verified: True` and via OCR — an unverified or `verified: None` echo is never
  accepted — `element_gone` verified and failed, named `element_state`
  (`no_state_data` ⇒ uncertain), `window_changed`, wait timer, the `none`
  declaration emitting no verified/failed event, and not-dispatched executions
  never verifying;
* event semantics: verified step → `TaskStepExecuted` + `TaskStepVerified` and
  no failure; failed verification → `TaskStepFailed`; rejected step → no
  `TaskStepExecuted`; `TaskStepCompleted` never emitted;
* AT-SPI guard: advisory timeout keeps the slot until the worker ends, slot
  release afterwards, saturation → `busy`, circuit breaker opening and
  recovering, concurrency ceiling, zero deadlines rejected, and the selector
  falling back to vision with an `unavailable` attempt;
* real-thread lifecycle (`tests/test_computer_control_atspi_guard_threads.py`):
  two `asyncio.to_thread` workers blocked on `threading.Event`, both callers
  timing out, a third call refused without starting a third worker, slots
  released only when the real workers return, and caller cancellation keeping
  the slot occupied.

These are mocked tests only. No live desktop, AT-SPI session or input device was
exercised.

---

## 6. Roadmap

| Milestone | Scope |
|---|---|
| M1 (done) | context, `StepSpec`, step events, `ToolSelector`, tests, docs |
| M2 (done) | `ActionExecutor` + `ActionVerifier`, coordinate validation, verification outcomes, `AtspiGuard`, step event semantics, tests, docs |
| M3 | `RecoveryManager`, `PermissionManager`, `desktop_task` / `accessibility_control` / `vision_locate` tools |
| M4 | multi-step planning, progress, cancellation, timeouts, end-to-end mocked workflows |
| M5 | real Hyprland validation, full regression, voice/PTT checks |
