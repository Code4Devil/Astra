"""Bounded AT-SPI execution (Phase 4, M2).

``AccessibilityController`` runs every pyatspi/D-Bus call on a worker thread
(``asyncio.to_thread``). Two consequences matter for an orchestrator:

1. A slow or hung application can keep a worker thread blocked for an
   unbounded time. ``asyncio.wait_for`` around such a call stops *the waiter*,
   not the thread, and Python offers no supported way to cancel a running
   thread.
2. Nothing in the controller bounds how many of those calls may be in flight,
   so a retry loop could pile up blocked threads until the process is starved.

:class:`AtspiGuard` adds the missing policy without pretending to cancel
anything:

* **Bounded concurrency.** A semaphore admits at most ``concurrency`` calls.
  The slot is released by the *task's* done-callback, not by the waiter, so an
  abandoned (timed-out) call keeps its slot until its worker actually returns.
* **Bounded acquire.** Waiting for a slot is itself deadline-bound; when no
  slot is free the caller gets ``busy`` immediately instead of queueing
  forever.
* **Circuit breaker.** After ``failure_threshold`` consecutive timeouts or
  errors the guard reports ``unavailable`` for ``cooldown_seconds`` so callers
  fall back to vision instead of hammering a wedged accessibility bus.

Advisory semantics are preserved and documented: a ``timeout`` outcome means
"this coroutine stopped waiting"; the orphaned worker finishes in the
background, and the guard's ``outstanding`` counter shows it.

Both deadlines must be strictly positive. Zero is rejected at construction
rather than silently accepted, because ``asyncio.wait_for(coro, 0)`` cancels
before the semaphore is even tried (every call would report ``busy``) and a zero
operation deadline would time out every admitted call while still holding its
slot.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Dict, Optional

logger = logging.getLogger("astra.computer_control.orchestrator.atspi_guard")

STATUS_OK = "ok"
STATUS_TIMEOUT = "timeout"
STATUS_BUSY = "busy"
STATUS_UNAVAILABLE = "unavailable"
STATUS_ERROR = "error"

DEFAULT_CONCURRENCY = 2
DEFAULT_ACQUIRE_TIMEOUT_SECONDS = 0.25
DEFAULT_OPERATION_TIMEOUT_SECONDS = 5.0
DEFAULT_FAILURE_THRESHOLD = 5
DEFAULT_COOLDOWN_SECONDS = 15.0


@dataclass(frozen=True)
class AtspiOutcome:
    """Result of one guarded AT-SPI call."""

    status: str
    value: Any = None
    reason: str = ""
    message: str = ""
    admitted: bool = False
    duration_ms: float = 0.0
    outstanding: int = 0

    @property
    def ok(self) -> bool:
        return self.status == STATUS_OK

    @property
    def transient(self) -> bool:
        """True when retrying later may succeed (busy/timeout)."""
        return self.status in (STATUS_BUSY, STATUS_TIMEOUT)

    def to_dict(self) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "status": self.status,
            "admitted": self.admitted,
            "outstanding": self.outstanding,
            "duration_ms": round(self.duration_ms, 1),
        }
        if self.reason:
            payload["reason"] = self.reason
        if self.message:
            payload["message"] = self.message
        return payload


class AtspiGuard:
    """Admission control, deadlines and a circuit breaker for AT-SPI calls."""

    def __init__(
        self,
        concurrency: int = DEFAULT_CONCURRENCY,
        acquire_timeout: float = DEFAULT_ACQUIRE_TIMEOUT_SECONDS,
        operation_timeout: float = DEFAULT_OPERATION_TIMEOUT_SECONDS,
        failure_threshold: int = DEFAULT_FAILURE_THRESHOLD,
        cooldown_seconds: float = DEFAULT_COOLDOWN_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.concurrency = max(1, int(concurrency))
        acquire = float(acquire_timeout)
        operation = float(operation_timeout)
        if acquire <= 0:
            raise ValueError(
                "acquire_timeout must be greater than 0: asyncio.wait_for(coro, 0) "
                "cancels before the semaphore is even tried, which would make every "
                "call return 'busy' forever. Use a small positive value (e.g. 0.05)."
            )
        if operation <= 0:
            raise ValueError(
                "operation_timeout must be greater than 0: a zero deadline makes "
                "every admitted call time out and hold its slot until the worker "
                "returns. Use a small positive value (e.g. 0.5)."
            )
        self.acquire_timeout = acquire
        self.operation_timeout = operation
        self.failure_threshold = max(1, int(failure_threshold))
        self.cooldown_seconds = max(0.0, float(cooldown_seconds))
        self._clock = clock
        self._slots: Optional[asyncio.Semaphore] = None
        self._outstanding = 0
        self._consecutive_failures = 0
        self._open_until = 0.0
        self._timeouts = 0
        self._errors = 0
        self._busy = 0
        self._completed = 0

    # ------------------------------------------------------------------ state
    @property
    def open(self) -> bool:
        """True while the breaker is tripped (accessibility treated as down)."""
        return self._clock() < self._open_until

    @property
    def available(self) -> bool:
        return not self.open

    @property
    def outstanding(self) -> int:
        return self._outstanding

    def snapshot(self) -> Dict[str, Any]:
        return {
            "available": self.available,
            "open_until_in_seconds": round(max(0.0, self._open_until - self._clock()), 2),
            "outstanding": self._outstanding,
            "concurrency": self.concurrency,
            "consecutive_failures": self._consecutive_failures,
            "timeouts": self._timeouts,
            "errors": self._errors,
            "busy_events": self._busy,
            "completed": self._completed,
        }

    # -------------------------------------------------------------------- run
    async def run(
        self,
        factory: Callable[[], Awaitable[Any]],
    ) -> AtspiOutcome:
        """Runs one AT-SPI call under the guard.

        ``factory`` is only invoked once a slot is admitted, so a rejected call
        never creates a coroutine that would have to be discarded.
        """
        if self.open:
            return AtspiOutcome(
                STATUS_UNAVAILABLE,
                reason="circuit_open",
                message=(
                    "Accessibility is temporarily disabled after repeated failures; "
                    "using the visual fallback until the cooldown expires."
                ),
                outstanding=self._outstanding,
            )

        semaphore = self._semaphore()
        try:
            await asyncio.wait_for(semaphore.acquire(), timeout=self.acquire_timeout)
        except asyncio.TimeoutError:
            self._busy += 1
            return AtspiOutcome(
                STATUS_BUSY,
                reason="saturated",
                message=(
                    f"All {self.concurrency} accessibility slots are busy; "
                    "not queueing another blocked call."
                ),
                outstanding=self._outstanding,
            )

        self._outstanding += 1
        started = self._clock()
        try:
            task = asyncio.ensure_future(factory())
        except Exception as exc:  # pragma: no cover - defensive
            self._release()
            self._note_failure()
            return AtspiOutcome(
                STATUS_ERROR, reason="call_failed", message=str(exc), admitted=True
            )

        task.add_done_callback(self._on_done)
        try:
            value = await asyncio.wait_for(
                asyncio.shield(task), timeout=self.operation_timeout
            )
        except asyncio.TimeoutError:
            self._timeouts += 1
            self._note_failure()
            return AtspiOutcome(
                STATUS_TIMEOUT,
                reason="deadline_exceeded",
                message=(
                    f"Accessibility did not answer within {self.operation_timeout}s. "
                    "The worker thread keeps running (threads cannot be cancelled); "
                    "its slot stays reserved until it returns."
                ),
                admitted=True,
                duration_ms=(self._clock() - started) * 1000.0,
                outstanding=self._outstanding,
            )
        except asyncio.CancelledError:
            # The caller was cancelled; the worker task keeps its slot and is
            # released by the done-callback when it finishes.
            raise
        except Exception as exc:
            self._errors += 1
            self._note_failure()
            return AtspiOutcome(
                STATUS_ERROR,
                reason="call_failed",
                message=str(exc),
                admitted=True,
                duration_ms=(self._clock() - started) * 1000.0,
                outstanding=self._outstanding,
            )

        self._completed += 1
        self._note_success()
        return AtspiOutcome(
            STATUS_OK,
            value=value,
            admitted=True,
            duration_ms=(self._clock() - started) * 1000.0,
            outstanding=self._outstanding,
        )

    def reset(self) -> None:
        """Clears breaker state (used by tests and explicit recovery)."""
        self._consecutive_failures = 0
        self._open_until = 0.0

    # --------------------------------------------------------------- internals
    def _semaphore(self) -> asyncio.Semaphore:
        # Created lazily so the guard can be constructed without a running loop.
        if self._slots is None:
            self._slots = asyncio.Semaphore(self.concurrency)
        return self._slots

    def _release(self) -> None:
        self._outstanding = max(0, self._outstanding - 1)
        semaphore = self._slots
        if semaphore is not None:
            semaphore.release()

    def _on_done(self, task: "asyncio.Future[Any]") -> None:
        self._release()
        # Retrieve the exception of an abandoned task so asyncio does not log
        # "exception was never retrieved" for a call we stopped waiting on.
        if not task.cancelled():
            try:
                task.exception()
            except Exception:  # pragma: no cover - defensive
                pass

    def _note_failure(self) -> None:
        self._consecutive_failures += 1
        if self._consecutive_failures >= self.failure_threshold:
            self._open_until = self._clock() + self.cooldown_seconds
            self._consecutive_failures = 0
            logger.warning(
                "atspi_guard_circuit_open cooldown_seconds=%s", self.cooldown_seconds
            )

    def _note_success(self) -> None:
        self._consecutive_failures = 0
