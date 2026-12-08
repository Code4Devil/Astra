"""Real-thread lifecycle tests for :class:`AtspiGuard` (Phase 4, M2 audit).

These tests use ``asyncio.to_thread`` with workers blocked on
``threading.Event``, so they exercise the actual thread/executor lifecycle
instead of a coroutine stand-in. ``asyncio.sleep`` is used only to poll for a
state change, never as the worker itself.

What is asserted:

* two blocked AT-SPI operations keep their slots after their callers time out,
  so a third request is refused as ``busy`` and no third worker starts;
* the slots are released only when the real workers return;
* cancelling the calling task mid-operation does not release the slot early.
"""

import asyncio
import threading
import time
import unittest

from astra.computer_control.orchestrator import (
    STATUS_BUSY,
    STATUS_OK,
    STATUS_TIMEOUT,
    AtspiGuard,
)


async def wait_until(predicate, timeout=3.0, interval=0.01):
    """Polls ``predicate`` without blocking the loop."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        await asyncio.sleep(interval)
    return bool(predicate())


class TestAtspiGuardRealThreadLifecycle(unittest.IsolatedAsyncioTestCase):
    async def test_saturation_after_timeouts_bounds_real_workers(self):
        gate = threading.Event()
        live = {"now": 0, "peak": 0}

        def blocking_worker():
            live["now"] += 1
            live["peak"] = max(live["peak"], live["now"])
            try:
                gate.wait(10)
            finally:
                live["now"] -= 1
            return "late"

        guard = AtspiGuard(concurrency=2, acquire_timeout=0.1, operation_timeout=0.15)
        try:
            first = asyncio.create_task(guard.run(lambda: asyncio.to_thread(blocking_worker)))
            second = asyncio.create_task(guard.run(lambda: asyncio.to_thread(blocking_worker)))

            # Both calls must really be running inside their worker threads.
            self.assertTrue(await wait_until(lambda: live["now"] == 2))

            results = await asyncio.gather(first, second)
            self.assertEqual([r.status for r in results], [STATUS_TIMEOUT, STATUS_TIMEOUT])
            self.assertEqual(guard.snapshot()["outstanding"], 2)

            third = await guard.run(lambda: asyncio.to_thread(blocking_worker))

            self.assertEqual(third.status, STATUS_BUSY)
            self.assertFalse(third.admitted)
            self.assertEqual(live["now"], 2, "a refused call must not start a worker")
            self.assertEqual(live["peak"], 2)
        finally:
            gate.set()

        self.assertTrue(await wait_until(lambda: guard.snapshot()["outstanding"] == 0))
        self.assertEqual(live["now"], 0)
        self.assertEqual(live["peak"], 2)

        recovered = await guard.run(lambda: asyncio.to_thread(lambda: "ok"))
        self.assertEqual(recovered.status, STATUS_OK)
        self.assertEqual(recovered.value, "ok")

    async def test_caller_cancellation_keeps_slot_until_worker_returns(self):
        gate = threading.Event()
        live = {"now": 0}

        def blocking_worker():
            live["now"] += 1
            try:
                gate.wait(10)
            finally:
                live["now"] -= 1
            return "late"

        guard = AtspiGuard(concurrency=1, acquire_timeout=0.1, operation_timeout=5.0)
        try:
            task = asyncio.create_task(guard.run(lambda: asyncio.to_thread(blocking_worker)))
            self.assertTrue(await wait_until(lambda: live["now"] == 1))

            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task

            # The worker thread is still blocked, so the only slot stays taken.
            self.assertEqual(live["now"], 1)
            self.assertEqual(guard.snapshot()["outstanding"], 1)

            refused = await guard.run(lambda: asyncio.to_thread(blocking_worker))
            self.assertEqual(refused.status, STATUS_BUSY)
            self.assertEqual(live["now"], 1)
        finally:
            gate.set()

        self.assertTrue(await wait_until(lambda: guard.snapshot()["outstanding"] == 0))
        self.assertEqual(live["now"], 0)

        recovered = await guard.run(lambda: asyncio.to_thread(lambda: "ok"))
        self.assertEqual(recovered.status, STATUS_OK)


if __name__ == "__main__":
    unittest.main()
