"""
Server-Sent Events (SSE) Real-Time Streaming Endpoint for Astra 2.0.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import json
import logging
from typing import AsyncGenerator, Optional

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import StreamingResponse

from astra.api.security import SessionTokenAuth
from astra.events.bus import AsyncEventBus
from astra.events.events import BaseEvent

logger = logging.getLogger("astra.api.events")

router = APIRouter(prefix="/api/v2/events", tags=["events"])


@router.get("", response_class=StreamingResponse)
async def stream_live_events(
    request: Request,
    last_event_id: Optional[str] = Header(None, alias="Last-Event-ID"),
    max_events: Optional[int] = Query(None, description="Max number of events to yield before closing stream"),
    timeout_seconds: Optional[float] = Query(None, description="Max duration in seconds before closing stream"),
    _auth: str = Depends(SessionTokenAuth()),
) -> StreamingResponse:
    """
    Subscribes the client to live bus events via Server-Sent Events (SSE).
    Supports persistent connection for companions or finite streaming for CLI/tests.
    """
    event_bus: Optional[AsyncEventBus] = getattr(request.app.state, "event_bus", None)
    if not event_bus:
        async def _empty_stream() -> AsyncGenerator[str, None]:
            yield "event: error\ndata: {\"error\": \"EventBus not initialized\"}\n\n"
        return StreamingResponse(_empty_stream(), media_type="text/event-stream")

    client_queue: asyncio.Queue[BaseEvent] = asyncio.Queue(maxsize=200)

    def _enqueue(event: BaseEvent) -> None:
        try:
            client_queue.put_nowait(event)
        except asyncio.QueueFull:
            pass

    unsubscribe = event_bus.subscribe(BaseEvent, _enqueue)

    async def event_generator() -> AsyncGenerator[str, None]:
        start_time = datetime.now(timezone.utc)
        yielded_count = 0
        try:
            # Replay history if Last-Event-ID is given
            if last_event_id:
                history = event_bus.get_history(limit=50)
                replaying = (last_event_id in ("0", "all", "start"))
                for ev in history:
                    if replaying:
                        yield f"id: {ev.event_id}\nevent: {ev.event_type_name()}\ndata: {json.dumps(ev.to_dict())}\n\n"
                        yielded_count += 1
                        if max_events is not None and yielded_count >= max_events:
                            return
                    elif ev.event_id == last_event_id:
                        replaying = True

            # Initial connection heartbeat comment
            yield ": connected\n\n"

            # Stream live events
            while True:
                if max_events is not None and yielded_count >= max_events:
                    break

                if timeout_seconds is not None:
                    elapsed = (datetime.now(timezone.utc) - start_time).total_seconds()
                    remaining = timeout_seconds - elapsed
                    if remaining <= 0:
                        break
                    wait_time = min(remaining, 10.0)
                else:
                    wait_time = 15.0

                try:
                    event = await asyncio.wait_for(client_queue.get(), timeout=wait_time)
                    payload = json.dumps(event.to_dict())
                    yield f"id: {event.event_id}\nevent: {event.event_type_name()}\ndata: {payload}\n\n"
                    yielded_count += 1
                except asyncio.TimeoutError:
                    if timeout_seconds is not None and (datetime.now(timezone.utc) - start_time).total_seconds() >= timeout_seconds:
                        break
                    yield ": ping\n\n"
        except (asyncio.CancelledError, GeneratorExit):
            pass
        finally:
            unsubscribe()
            logger.debug("SSE client disconnected; unsubscribed from EventBus.")

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
