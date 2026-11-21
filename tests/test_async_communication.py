"""
Unit tests for Asynchronous Event Bus and Pub/Sub communication.
"""

import asyncio
import unittest

from astra.communication.event_bus import AsyncEventBus, Event, EventType


class TestAsyncCommunication(unittest.IsolatedAsyncioTestCase):
    async def test_event_bus_publish_subscribe(self):
        bus = AsyncEventBus()
        received_events = []

        def on_event(ev: Event):
            received_events.append(ev)

        sub_id = bus.subscribe(EventType.TASK_STARTED, on_event)

        # Publish matching event
        await bus.publish(EventType.TASK_STARTED, {"task_id": "123", "action": "test"})
        self.assertEqual(len(received_events), 1)
        self.assertEqual(received_events[0].data["task_id"], "123")

        # Publish non-matching event
        await bus.publish(EventType.TASK_COMPLETED, {"task_id": "123"})
        self.assertEqual(len(received_events), 1)

        # Unsubscribe
        self.assertTrue(bus.unsubscribe(sub_id))
        await bus.publish(EventType.TASK_STARTED, {"task_id": "456"})
        self.assertEqual(len(received_events), 1)

    async def test_wildcard_subscription(self):
        bus = AsyncEventBus()
        all_events = []

        sub_id = bus.subscribe("*", lambda ev: all_events.append(ev))

        await bus.publish(EventType.INPUT_RECEIVED, {"text": "hello"})
        await bus.publish(EventType.LLM_TOKEN, {"token": "world"})

        self.assertEqual(len(all_events), 2)
        bus.unsubscribe(sub_id)

    async def test_stream_listener(self):
        bus = AsyncEventBus()
        stream = bus.subscribe_stream(event_types=[EventType.LLM_TOKEN])

        tokens = []

        async def consumer():
            async for ev in stream:
                tokens.append(ev.data["token"])
                if len(tokens) == 3:
                    break

        consumer_task = asyncio.create_task(consumer())
        await asyncio.sleep(0.01)

        await bus.publish(EventType.LLM_TOKEN, {"token": "A"})
        await bus.publish(EventType.LLM_TOKEN, {"token": "B"})
        await bus.publish(EventType.LLM_TOKEN, {"token": "C"})

        await asyncio.wait_for(consumer_task, timeout=2.0)
        self.assertEqual(tokens, ["A", "B", "C"])


if __name__ == "__main__":
    unittest.main()
