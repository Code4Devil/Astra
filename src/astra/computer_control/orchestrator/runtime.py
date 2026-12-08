"""Shared AT-SPI guard ownership and orchestrator wiring (Phase 4, M3).

One process, one accessibility bus, one :class:`AtspiGuard`. This module is the
single place that constructs the guard and hands the *same* instance to every
component that can reach AT-SPI:

```
ComputerControlStack
  ├─ guard          AtspiGuard                     (the one shared instance)
  ├─ accessibility  AccessibilityController(guard=guard)
  ├─ selector       ToolSelector(guard=guard)
  ├─ executor       ActionExecutor(guard=guard, selector=selector)
  └─ verifier       ActionVerifier(guard=guard)
```

Why the controller is guarded *and* the orchestrator wraps again: the
controller is the only module that issues pyatspi/D-Bus calls, so guarding it
protects direct callers too (a future actuator, a diagnostic endpoint). The
orchestrator keeps its own wrapping so it can turn a refusal into a step-level
reason instead of a lookup error. Both use the same guard instance, and
:meth:`AtspiGuard.run` is re-entrant per task, so the inner call reuses the
outer slot instead of acquiring a second one — no nesting and no deadlock even
at ``concurrency=1``.

Nothing here starts a server, registers a tool or changes another subsystem: it
is composition plus lifecycle (``aclose`` / async context manager).
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, Optional

from astra.computer_control.accessibility import AccessibilityController
from astra.computer_control.orchestrator.atspi_guard import (
    DEFAULT_ACQUIRE_TIMEOUT_SECONDS,
    DEFAULT_CONCURRENCY,
    DEFAULT_COOLDOWN_SECONDS,
    DEFAULT_FAILURE_THRESHOLD,
    DEFAULT_OPERATION_TIMEOUT_SECONDS,
    AtspiGuard,
)
from astra.computer_control.orchestrator.execution import ActionExecutor
from astra.computer_control.orchestrator.selection import ToolSelector
from astra.computer_control.orchestrator.verification import ActionVerifier

logger = logging.getLogger("astra.computer_control.orchestrator.runtime")


class ComputerControlStack:
    """Owns the shared guard and every orchestrator component that uses it."""

    def __init__(
        self,
        *,
        accessibility: Optional[Any] = None,
        visual: Optional[Any] = None,
        actuator: Optional[Any] = None,
        app_launcher: Optional[Any] = None,
        hyprland: Optional[Any] = None,
        screen: Optional[Any] = None,
        ydotool_backend: Optional[Any] = None,
        ydotool: Optional[Any] = None,
        input_backend: Optional[Any] = None,
        guard: Optional[AtspiGuard] = None,
        concurrency: int = DEFAULT_CONCURRENCY,
        acquire_timeout: float = DEFAULT_ACQUIRE_TIMEOUT_SECONDS,
        operation_timeout: float = DEFAULT_OPERATION_TIMEOUT_SECONDS,
        failure_threshold: int = DEFAULT_FAILURE_THRESHOLD,
        cooldown_seconds: float = DEFAULT_COOLDOWN_SECONDS,
        clock: Any = None,
    ) -> None:
        # Resolve an optional safe ydotool backend (M3.2). A caller may pass it
        # under any of the common keyword names; default to a lazily created one
        # so the stack always exposes a backend without forcing a subprocess.
        resolved_ydotool = ydotool_backend if ydotool_backend is not None else ydotool
        if resolved_ydotool is None:
            resolved_ydotool = input_backend
        if resolved_ydotool is None:
            try:
                from astra.computer_control.ydotool_backend import YdotoolBackend

                resolved_ydotool = YdotoolBackend()
            except Exception:  # pragma: no cover - defensive
                resolved_ydotool = None
        self.ydotool_backend = resolved_ydotool
        self.ydotool = resolved_ydotool
        self.input_backend = resolved_ydotool

        # Exactly one guard is created here (or supplied by the caller); no
        # component constructs its own.
        self.guard: AtspiGuard = guard if guard is not None else AtspiGuard(
            concurrency=concurrency,
            acquire_timeout=acquire_timeout,
            operation_timeout=operation_timeout,
            failure_threshold=failure_threshold,
            cooldown_seconds=cooldown_seconds,
        )

        # Refuse to adopt a guard that has already been shut down: silently
        # reusing a closed guard would make every call report 'unavailable'
        # with no indication that shutdown happened elsewhere.
        if getattr(self.guard, "closed", False):
            raise ValueError(
                "The supplied AtspiGuard is already closed. Reopen it (reopen()) "
                "or build a fresh guard before constructing the stack."
            )

        if accessibility is None:
            accessibility = AccessibilityController(guard=self.guard)
        else:
            existing = getattr(accessibility, "guard", None)
            if existing is None:
                setattr(accessibility, "guard", self.guard)
            elif existing is not self.guard:
                raise ValueError(
                    "The accessibility controller is already guarded by a different "
                    "AtspiGuard. One guard must own every AT-SPI path: pass that same "
                    "guard (or omit it) instead of creating a second one."
                )

        self.accessibility = accessibility
        self.selector = ToolSelector(
            accessibility=accessibility, visual=visual, guard=self.guard, clock=clock
        )
        self.executor = ActionExecutor(
            accessibility=accessibility,
            visual=visual,
            actuator=actuator,
            ydotool_backend=resolved_ydotool,
            app_launcher=app_launcher,
            hyprland=hyprland,
            selector=self.selector,
            guard=self.guard,
            clock=clock,
        )
        # Expose the safe input backend on the executor as well, without
        # changing its constructor signature.
        try:
            setattr(self.executor, "ydotool_backend", resolved_ydotool)
            setattr(self.executor, "ydotool", resolved_ydotool)
            setattr(self.executor, "input_backend", resolved_ydotool)
        except Exception:  # pragma: no cover - defensive
            pass
        self.verifier = ActionVerifier(
            accessibility=accessibility,
            visual=visual,
            screen=screen,
            hyprland=hyprland,
            guard=self.guard,
            clock=clock,
        )
        self._closed = False
        self._aclose_lock: Optional[asyncio.Lock] = None

    # ------------------------------------------------------------------ state
    @property
    def closed(self) -> bool:
        return self._closed

    def guard_status(self) -> Dict[str, Any]:
        """Admission, breaker and shutdown state of the one shared guard."""
        status = self.guard.snapshot()
        status["closed"] = self._closed or bool(status.get("closed"))
        return status

    # -------------------------------------------------------------- lifecycle
    async def aclose(self, drain_timeout: float = 5.0) -> Dict[str, Any]:
        """Shuts the stack down without cancelling work already dispatched.

        Stops the (optional) accessibility event monitor, refuses new AT-SPI
        admissions, then waits up to ``drain_timeout`` for orphaned workers to
        release their slots. An AT-SPI call already running in a thread cannot be
        cancelled, so this drains rather than aborts. Idempotent and safe under
        concurrent calls: a second caller awaits the first and gets
        ``already_closed``.
        """
        if self._aclose_lock is None:
            self._aclose_lock = asyncio.Lock()
        async with self._aclose_lock:
            if self._closed:
                return {
                    "status": "already_closed",
                    "drained": self.guard.outstanding == 0,
                    "outstanding": self.guard.outstanding,
                }
            self._closed = True

            stop_monitor = getattr(self.accessibility, "stop_event_monitor", None)
            if callable(stop_monitor):
                try:
                    stop_monitor()
                except Exception as exc:  # pragma: no cover - host dependent
                    logger.debug("accessibility_monitor_stop_failed error=%s", exc)

            self.guard.close()
            drained = await self.guard.drain(timeout=drain_timeout)
            if not drained:
                logger.warning(
                    "computer_control_stack_close_outstanding outstanding=%s",
                    self.guard.outstanding,
                )
            return {"status": "closed", "drained": drained, "outstanding": self.guard.outstanding}

    async def __aenter__(self) -> "ComputerControlStack":
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        await self.aclose()

    def __repr__(self) -> str:  # pragma: no cover - diagnostics only
        return (
            f"ComputerControlStack(guard={self.guard!r}, closed={self._closed}, "
            f"outstanding={self.guard.outstanding})"
        )


def build_computer_control_stack(**kwargs: Any) -> ComputerControlStack:
    """Builds the stack from existing Phase 1-3 implementations.

    Keyword arguments are forwarded to :class:`ComputerControlStack`; a caller
    that already owns a guard passes it as ``guard=`` so this remains the only
    construction point rather than a second owner.
    """
    return ComputerControlStack(**kwargs)
