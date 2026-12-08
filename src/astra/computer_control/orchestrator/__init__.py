"""
Computer-control orchestrator (Phase 4).

M1 shipped the execution data model and tool selection policy:

* :class:`TaskExecutionContext` / :class:`StepSpec` / :class:`ActionLogEntry`
* :class:`ToolSelector` (AT-SPI -> visual fallback -> clarification)

M2 adds the execution and verification halves of one step:

* :class:`AtspiGuard` — bounded, deadline-aware, circuit-broken AT-SPI calls
* :class:`ActionExecutor` — semantic and visually validated actuation
* :class:`ActionVerifier` — verified / failed / uncertain outcomes
* :func:`publish_step_started` / :func:`publish_step_outcome` — event semantics

Nothing here spawns processes, captures screenshots for its own sake or invents
input primitives; it composes the existing Phase 1-3 implementations. Planning,
multi-step recovery, approvals and the LLM-facing tools arrive in M3+.
"""

from astra.computer_control.orchestrator.atspi_guard import (
    DEFAULT_ACQUIRE_TIMEOUT_SECONDS,
    DEFAULT_CONCURRENCY,
    DEFAULT_COOLDOWN_SECONDS,
    DEFAULT_FAILURE_THRESHOLD,
    DEFAULT_OPERATION_TIMEOUT_SECONDS,
    STATUS_BUSY,
    STATUS_ERROR,
    STATUS_OK,
    STATUS_TIMEOUT,
    STATUS_UNAVAILABLE,
    AtspiGuard,
    AtspiOutcome,
)
from astra.computer_control.orchestrator.context import (
    DEFAULT_TASK_TIMEOUT_SECONDS,
    MAX_OBSERVATIONS,
    MAX_TASK_TIMEOUT_SECONDS,
    STEP_EXPECTATIONS,
    STEP_VERBS,
    ActionLogEntry,
    StepSpec,
    TaskCancelled,
    TaskExecutionContext,
    TaskExpired,
    TaskStopped,
)
from astra.computer_control.orchestrator.execution import (
    DEFAULT_MAX_VISUAL_AGE_SECONDS,
    STATUS_CANCELLED,
    STATUS_EXECUTED,
    STATUS_REJECTED,
    ActionExecutor,
    ExecutionResult,
)
from astra.computer_control.orchestrator.selection import (
    DEFAULT_ATSPI_TIMEOUT_SECONDS,
    STRATEGY_ACCESSIBILITY,
    STRATEGY_NONE,
    STRATEGY_VISION,
    STATUS_NEEDS_CLARIFICATION,
    STATUS_NOT_FOUND,
    STATUS_SELECTED,
    AtspiCallError,
    SelectionResult,
    ToolSelector,
)
from astra.computer_control.orchestrator.runtime import (
    ComputerControlStack,
    build_computer_control_stack,
)
try:
    from astra.computer_control.ydotool_backend import YdotoolBackend
except Exception:  # pragma: no cover - defensive
    YdotoolBackend = None
from astra.computer_control.orchestrator.telemetry import (
    build_step_started,
    outcome_summary,
    publish_step_outcome,
    publish_step_started,
)
from astra.computer_control.orchestrator.verification import (
    OUTCOME_FAILED,
    OUTCOME_UNCERTAIN,
    OUTCOME_VERIFIED,
    ActionVerifier,
    VerificationResult,
)

__all__ = [
    "ActionExecutor",
    "ActionLogEntry",
    "ActionVerifier",
    "YdotoolBackend",
    "AtspiCallError",
    "ComputerControlStack",
    "build_computer_control_stack",
    "AtspiGuard",
    "AtspiOutcome",
    "DEFAULT_ACQUIRE_TIMEOUT_SECONDS",
    "DEFAULT_ATSPI_TIMEOUT_SECONDS",
    "DEFAULT_CONCURRENCY",
    "DEFAULT_COOLDOWN_SECONDS",
    "DEFAULT_FAILURE_THRESHOLD",
    "DEFAULT_MAX_VISUAL_AGE_SECONDS",
    "DEFAULT_OPERATION_TIMEOUT_SECONDS",
    "DEFAULT_TASK_TIMEOUT_SECONDS",
    "ExecutionResult",
    "MAX_OBSERVATIONS",
    "MAX_TASK_TIMEOUT_SECONDS",
    "OUTCOME_FAILED",
    "OUTCOME_UNCERTAIN",
    "OUTCOME_VERIFIED",
    "STATUS_BUSY",
    "STATUS_CANCELLED",
    "STATUS_ERROR",
    "STATUS_EXECUTED",
    "STATUS_NEEDS_CLARIFICATION",
    "STATUS_NOT_FOUND",
    "STATUS_OK",
    "STATUS_REJECTED",
    "STATUS_SELECTED",
    "STATUS_TIMEOUT",
    "STATUS_UNAVAILABLE",
    "STEP_EXPECTATIONS",
    "STEP_VERBS",
    "STRATEGY_ACCESSIBILITY",
    "STRATEGY_NONE",
    "STRATEGY_VISION",
    "SelectionResult",
    "StepSpec",
    "TaskCancelled",
    "TaskExecutionContext",
    "TaskExpired",
    "TaskStopped",
    "ToolSelector",
    "VerificationResult",
    "build_step_started",
    "outcome_summary",
    "publish_step_outcome",
    "publish_step_started",
]
