"""
Asynchronous Event Bus for decoupled, non-blocking communication across Astra subsystems.
Enables real-time streaming, reactive UI updates, and async coordination between Perception, Brain, Capabilities, and Communication.
"""

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Callable, Dict, List, Optional, Set, AsyncGenerator
import uuid

from astra.utils.logging import setup_logger

logger = setup_logger("astra.communication.event_bus")


class EventType(str, Enum):
    """Core event types emitted across the Astra runtime."""
    INPUT_RECEIVED = "input.received"
    INTENT_PARSED = "brain.intent.parsed"
    PLAN_CREATED = "brain.plan.created"
    SECURITY_CHALLENGE = "security.challenge"
    SECURITY_RESOLVED = "security.resolved"
    TASK_STARTED = "capability.task.started"
    TASK_PROGRESS = "capability.task.progress"
    TASK_COMPLETED = "capability.task.completed"
    TASK_FAILED = "capability.task.failed"
    LLM_TOKEN = "brain.llm.token"
    LLM_RESPONSE = "brain.llm.response"
    VOICE_STATE = "perception.voice.state"
    SYSTEM_STATUS = "runtime.status"
    GENERIC = "astra.event"


@dataclass
class Event:
    """Standardized event packet."""
    event_type: str
    data: Dict[str, Any] = field(default_factory=dict)
    event_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    timestamp: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "event_id": self.event_id,
            "event_type": self.event_type,
            "data": self.data,
            "timestamp": self.timestamp.isoformat(),
        }


class AsyncEventBus:
    """
    High-performance asynchronous pub/sub event bus.
    Supports async subscriber callbacks, broadcast streams (for SSE/WebSocket),
    and thread-safe dispatch from synchronous capabilities or worker threads.
    """

    def __init__(self) -> None:
        self._subscribers: Dict[str, Dict[str, Callable[[Event], Any]]] = {}
        self._wildcard_subscribers: Dict[str, Callable[[Event], Any]] = {}
        self._listener_queues: Set[asyncio.Queue[Event]] = set()
        self._loop: Optional[asyncio.AbstractEventLoop] = None

    def _ensure_loop(self) -> asyncio.AbstractEventLoop:
        try:
            return asyncio.get_running_loop()
        except RuntimeError:
            if self._loop and self._loop.is_running():
                return self._loop
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            self._loop = loop
            return loop

    def _normalize_type(self, event_type: Any) -> str:
        if hasattr(event_type, "value"):
            return str(event_type.value)
        return str(event_type)

    def subscribe(self, event_type: Any, callback: Callable[[Event], Any]) -> str:
        """
        Subscribes a callback to an event type.
        Wildcard '*' subscribes to all events.
        Returns a unique subscription ID.
        """
        sub_id = str(uuid.uuid4())
        norm_type = self._normalize_type(event_type)
        if norm_type == "*":
            self._wildcard_subscribers[sub_id] = callback
        else:
            if norm_type not in self._subscribers:
                self._subscribers[norm_type] = {}
            self._subscribers[norm_type][sub_id] = callback
        return sub_id

    def unsubscribe(self, sub_id: str) -> bool:
        """Removes a subscription by ID."""
        if sub_id in self._wildcard_subscribers:
            del self._wildcard_subscribers[sub_id]
            return True
        for subs in self._subscribers.values():
            if sub_id in subs:
                del subs[sub_id]
                return True
        return False

    async def publish(self, event_or_type: Any, data: Optional[Dict[str, Any]] = None) -> Event:
        """
        Publishes an event asynchronously to all registered subscribers and stream queues.
        """
        if isinstance(event_or_type, Event):
            event = event_or_type
        else:
            event = Event(event_type=self._normalize_type(event_or_type), data=data or {})

        logger.debug(f"EventBus publish: [{event.event_type}] {event.event_id}")

        callbacks: List[Callable[[Event], Any]] = []

        # Target subscribers
        if event.event_type in self._subscribers:
            callbacks.extend(self._subscribers[event.event_type].values())

        # Wildcard subscribers
        callbacks.extend(self._wildcard_subscribers.values())

        # Dispatch to callbacks
        tasks = []
        for cb in callbacks:
            try:
                res = cb(event)
                if asyncio.iscoroutine(res):
                    tasks.append(asyncio.create_task(res))
            except Exception as e:
                logger.error(f"Error in EventBus callback for {event.event_type}: {e}")

        # Dispatch to stream queues
        for q in list(self._listener_queues):
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                logger.warning("Listener queue is full; dropping event.")

        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

        return event

    def publish_threadsafe(self, event_or_type: Any, data: Optional[Dict[str, Any]] = None) -> None:
        """
        Publishes an event thread-safely from synchronous code or worker threads.
        """
        try:
            loop = asyncio.get_running_loop()
            asyncio.create_task(self.publish(event_or_type, data))
        except RuntimeError:
            if self._loop and self._loop.is_running():
                asyncio.run_coroutine_threadsafe(self.publish(event_or_type, data), self._loop)
            else:
                # Synchronous fallback: run in fresh loop
                asyncio.run(self.publish(event_or_type, data))

    async def subscribe_stream(
        self,
        event_types: Optional[List[str]] = None,
        maxsize: int = 100
    ) -> AsyncGenerator[Event, None]:
        """
        Async generator yielding events as they arrive.
        Ideal for SSE / WebSocket client connections.
        """
        queue: asyncio.Queue[Event] = asyncio.Queue(maxsize=maxsize)
        self._listener_queues.add(queue)
        norm_types = {self._normalize_type(t) for t in event_types} if event_types else None
        try:
            while True:
                event = await queue.get()
                if norm_types is None or event.event_type in norm_types or "*" in norm_types:
                    yield event
                queue.task_done()
        finally:
            self._listener_queues.discard(queue)


# Singleton instance
_event_bus_instance: Optional[AsyncEventBus] = None


def get_event_bus() -> AsyncEventBus:
    """Returns the singleton AsyncEventBus instance."""
    global _event_bus_instance
    if _event_bus_instance is None:
        _event_bus_instance = AsyncEventBus()
    return _event_bus_instance
