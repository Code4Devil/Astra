"""
Asynchronous In-Process Event Bus for Astra 2.0.

Provides non-blocking, priority-queued, typed publish-subscribe event dispatching
with dead-letter error isolation, event history replay, and graceful teardown.
"""

from __future__ import annotations

import asyncio
from collections import deque
from datetime import datetime, timezone
import inspect
import logging
from typing import (
    Any,
    Awaitable,
    Callable,
    Deque,
    Dict,
    List,
    Optional,
    Set,
    Tuple,
    Type,
    Union,
)

from astra.events.events import BaseEvent, EventPriority

logger = logging.getLogger("astra.events.bus")

EventHandler = Callable[[Any], Union[None, Awaitable[None]]]
DeadLetterHandler = Callable[[BaseEvent, Exception], Union[None, Awaitable[None]]]


class DeadLetterRecord:
    """Immutable record of an unhandled event processing failure."""

    def __init__(self, event: BaseEvent, exception: Exception, handler_name: str):
        self.event = event
        self.exception = exception
        self.handler_name = handler_name
        self.timestamp = datetime.now(timezone.utc)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "event": self.event.to_dict(),
            "exception_type": type(self.exception).__name__,
            "exception_message": str(self.exception),
            "handler_name": self.handler_name,
            "timestamp": self.timestamp.isoformat(),
        }


class AsyncEventBus:
    """
    Central Asynchronous Priority Event Bus for Astra 2.0.

    Features:
    - Priority-based FIFO ordering (CRITICAL -> HIGH -> NORMAL -> LOW)
    - Strongly-typed and hierarchical subscriptions (e.g. BaseEvent receives all)
    - Dead-letter containment ensuring subscriber crashes never destabilize the daemon
    - Bounded in-memory event history for SSE reconnections and diagnostics
    - Thread-safe and non-blocking asynchronous publishing
    """

    def __init__(
        self,
        max_queue_size: int = 10000,
        history_size: int = 250,
        dead_letter_size: int = 100,
    ):
        self._queue: asyncio.PriorityQueue[Tuple[int, int, BaseEvent]] = asyncio.PriorityQueue(
            maxsize=max_queue_size
        )
        self._counter: int = 0  # Monotonic counter for stable tie-breaking in priority queue
        self._subscribers: Dict[Any, List[EventHandler]] = {}
        self._dead_letter_subscribers: List[DeadLetterHandler] = []
        self._history: Deque[BaseEvent] = deque(maxlen=history_size)
        self._dead_letters: Deque[DeadLetterRecord] = deque(maxlen=dead_letter_size)
        
        self._running: bool = False
        self._worker_task: Optional[asyncio.Task[None]] = None
        self._active_dispatch_tasks: Set[asyncio.Task[Any]] = set()
        self._idle_event: asyncio.Event = asyncio.Event()
        self._idle_event.set()

    @property
    def is_running(self) -> bool:
        """Indicates whether the dispatch loop is actively processing events."""
        return self._running

    @property
    def pending_events_count(self) -> int:
        """Returns the number of events waiting in the queue."""
        return self._queue.qsize()

    def subscribe(
        self,
        event_filter: Union[Type[BaseEvent], str, None],
        handler: EventHandler,
    ) -> Callable[[], None]:
        """
        Subscribes a callback to events matching the filter.

        :param event_filter: Event class (e.g. WindowChanged, BaseEvent for all),
                             canonical string event type, or None for all events.
        :param handler: Callable (sync or async) accepting the event instance.
        :return: An unsubscribe zero-argument callable.
        """
        key = event_filter if event_filter is not None else BaseEvent
        if key not in self._subscribers:
            self._subscribers[key] = []
        self._subscribers[key].append(handler)

        def unsubscribe() -> None:
            if key in self._subscribers and handler in self._subscribers[key]:
                self._subscribers[key].remove(handler)
                if not self._subscribers[key]:
                    del self._subscribers[key]

        return unsubscribe

    def subscribe_dead_letter(self, handler: DeadLetterHandler) -> Callable[[], None]:
        """Subscribes to dead-letter notifications when handlers fail."""
        self._dead_letter_subscribers.append(handler)

        def unsubscribe() -> None:
            if handler in self._dead_letter_subscribers:
                self._dead_letter_subscribers.remove(handler)

        return unsubscribe

    async def publish(self, event: BaseEvent) -> None:
        """
        Publishes an event onto the priority queue.
        Priority is inverted (-priority.value) so higher priority numbers pop first.
        """
        if not self._running:
            logger.warning("Event published while EventBus is not running: %s", event.event_type_name())

        self._counter += 1
        priority_key = -int(event.priority.value)
        self._idle_event.clear()
        await self._queue.put((priority_key, self._counter, event))
        self._history.append(event)

    def publish_nowait(self, event: BaseEvent) -> None:
        """Non-blocking publish for synchronous callbacks on the event loop."""
        self._counter += 1
        priority_key = -int(event.priority.value)
        self._idle_event.clear()
        self._queue.put_nowait((priority_key, self._counter, event))
        self._history.append(event)

    async def start(self) -> None:
        """Starts the background event dispatch worker loop."""
        if self._running:
            return
        self._running = True
        self._idle_event.set()
        loop = asyncio.get_running_loop()
        self._worker_task = loop.create_task(
            self._dispatch_loop(), name="astra-event-bus-worker"
        )
        logger.info("Astra AsyncEventBus started successfully.")

    async def stop(self, timeout: float = 3.0) -> None:
        """
        Stops the event bus gracefully.
        Waits up to `timeout` seconds for pending events and active handlers to finish.
        """
        if not self._running:
            return
        self._running = False
        logger.info("Stopping Astra AsyncEventBus (draining pending events)...")

        # Allow worker loop to drain queue if possible
        try:
            if not self._queue.empty():
                await asyncio.wait_for(self.wait_idle(), timeout=timeout)
        except (asyncio.TimeoutError, Exception) as exc:
            logger.warning("EventBus drain timed out or failed: %s", exc)

        # Cancel main worker task
        if self._worker_task and not self._worker_task.done():
            self._worker_task.cancel()
            try:
                await self._worker_task
            except asyncio.CancelledError:
                pass

        # Cancel any active child dispatch tasks
        for task in list(self._active_dispatch_tasks):
            if not task.done():
                task.cancel()

        if self._active_dispatch_tasks:
            await asyncio.gather(*self._active_dispatch_tasks, return_exceptions=True)
            self._active_dispatch_tasks.clear()

        logger.info("Astra AsyncEventBus stopped.")

    async def wait_idle(self) -> None:
        """Waits until all pending queued events and active handlers have completed."""
        while not self._queue.empty() or self._active_dispatch_tasks:
            await asyncio.sleep(0.01)
        self._idle_event.set()

    def get_history(self, limit: int = 100) -> List[BaseEvent]:
        """Returns the most recent events from the in-memory ring buffer."""
        items = list(self._history)
        return items[-limit:]

    def get_dead_letters(self, limit: int = 50) -> List[DeadLetterRecord]:
        """Returns the most recent unhandled event failures."""
        items = list(self._dead_letters)
        return items[-limit:]

    def _get_matching_handlers(self, event: BaseEvent) -> List[EventHandler]:
        """Identifies all handlers subscribed to this specific event class, base classes, or string keys."""
        matched: List[EventHandler] = []
        event_cls = type(event)
        event_name = event.event_type_name()

        for key, handlers in list(self._subscribers.items()):
            if key is None or key is BaseEvent:
                matched.extend(handlers)
            elif isinstance(key, type) and issubclass(event_cls, key):
                matched.extend(handlers)
            elif isinstance(key, str) and (key == "*" or key == event_name):
                matched.extend(handlers)

        # Remove duplicates while preserving order
        seen: Set[EventHandler] = set()
        unique: List[EventHandler] = []
        for h in matched:
            if h not in seen:
                seen.add(h)
                unique.append(h)
        return unique

    async def _dispatch_loop(self) -> None:
        """Continuous consumer loop popping events from the priority queue."""
        while self._running:
            try:
                # Wait for next priority item
                try:
                    prio_key, _, event = await asyncio.wait_for(self._queue.get(), timeout=0.2)
                except asyncio.TimeoutError:
                    if self._queue.empty() and not self._active_dispatch_tasks:
                        self._idle_event.set()
                    continue

                handlers = self._get_matching_handlers(event)
                if handlers:
                    # Spawn dispatch in tracked task
                    loop = asyncio.get_running_loop()
                    task = loop.create_task(
                        self._execute_handlers(event, handlers),
                        name=f"dispatch-{event.event_id[:8]}"
                    )
                    self._active_dispatch_tasks.add(task)
                    task.add_done_callback(self._active_dispatch_tasks.discard)

                self._queue.task_done()

            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.error("Unexpected error in EventBus worker loop: %s", exc, exc_info=True)

    async def _execute_handlers(self, event: BaseEvent, handlers: List[EventHandler]) -> None:
        """Executes matching handlers concurrently with dead-letter isolation."""
        async def _run_single(handler: EventHandler) -> None:
            handler_name = getattr(handler, "__qualname__", getattr(handler, "__name__", str(handler)))
            try:
                if inspect.iscoroutinefunction(handler):
                    await handler(event)
                else:
                    handler(event)
            except Exception as exc:
                logger.error(
                    "Handler '%s' failed on event '%s' (%s): %s",
                    handler_name,
                    event.event_type_name(),
                    event.event_id,
                    exc,
                    exc_info=True,
                )
                record = DeadLetterRecord(event, exc, handler_name)
                self._dead_letters.append(record)

                # Fanout to dead letter subscribers
                for dl_handler in list(self._dead_letter_subscribers):
                    try:
                        if inspect.iscoroutinefunction(dl_handler):
                            await dl_handler(event, exc)
                        else:
                            dl_handler(event, exc)
                    except Exception as dl_err:
                        logger.error("Dead-letter handler failed: %s", dl_err)

        await asyncio.gather(*[_run_single(h) for h in handlers], return_exceptions=True)
