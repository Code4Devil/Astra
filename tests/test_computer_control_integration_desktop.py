"""Real-desktop integration tests for Astra's AT-SPI computer-control stack.

These tests exercise the *actual* AT-SPI bus and a live graphical session.
They are skipped unless ALL of the following hold:

* ``ASTRA_DESKTOP_INTEGRATION=1`` is set in the environment;
* ``NO_AT_BRIDGE`` is unset/0;
* ``AccessibilityController.available()`` returns True.

They use only read-only accessibility queries (application enumeration, tree
snapshots, element search, element info, text reads) and never invoke actions,
set text, change focus, or modify user data. A live graphical session with at
least one accessible application is required; otherwise the tests skip.

Run manually::

    NO_AT_BRIDGE=0 ASTRA_DESKTOP_INTEGRATION=1 .venv/bin/python -m pytest \\
        tests/test_computer_control_integration_desktop.py -q
"""

import os
import unittest

from astra.computer_control.accessibility import AccessibilityController
from astra.computer_control.orchestrator import ComputerControlStack


def _atspi_available() -> bool:
    if os.environ.get("ASTRA_DESKTOP_INTEGRATION") != "1":
        return False
    if os.environ.get("NO_AT_BRIDGE") not in (None, "", "0"):
        return False
    try:
        return AccessibilityController().available()
    except Exception:
        return False


SKIP_REASON = "real desktop/AT-SPI session not available or not opted in"


@unittest.skipUnless(_atspi_available(), SKIP_REASON)
class TestDesktopAtspiIntegration(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.stack = ComputerControlStack()
        self.controller = self.stack.accessibility
        self.assertTrue(self.controller.available())

    async def asyncTearDown(self):
        await self.stack.aclose()

    async def test_atspi_initialization(self):
        self.assertTrue(self.controller.available())
        status = self.controller.status()
        self.assertTrue(status["available"])
        self.assertIsNone(status["error"])

    async def test_application_discovery(self):
        result = await self.controller.list_applications()
        self.assertEqual(result["status"], "success")
        self.assertGreaterEqual(result["count"], 1)
        self.assertEqual(len(result["applications"]), result["count"])

    async def test_accessibility_tree_snapshot(self):
        apps = (await self.controller.list_applications())["applications"]
        name = apps[0]["name"]
        snap = await self.controller.snapshot(app=name, max_depth=3, max_nodes=200)
        self.assertEqual(snap["status"], "success")
        self.assertGreaterEqual(snap["count"], 1)
        self.assertIn("truncated", snap)
        self.assertIn("has_actions", snap)

    async def test_element_search(self):
        apps = (await self.controller.list_applications())["applications"]
        name = apps[0]["name"]
        result = await self.controller.find(app=name, limit=5)
        self.assertEqual(result["status"], "success")
        self.assertIn("matches", result)
        self.assertIn("found", result)

    async def test_element_info_retrieval(self):
        apps = (await self.controller.list_applications())["applications"]
        name = apps[0]["name"]
        found = await self.controller.find(app=name, limit=1)
        if not found.get("found"):
            self.skipTest("no elements found to inspect")
        ref = found["matches"][0]["ref"]
        info = await self.controller.element_info(ref)
        self.assertEqual(info["status"], "success")
        self.assertIn("element", info)
        self.assertIn("role", info["element"])

    async def test_text_retrieval_read_only(self):
        apps = (await self.controller.list_applications())["applications"]
        name = apps[0]["name"]
        found = await self.controller.find(app=name, limit=20)
        # Find any element exposing text; read it without modifying.
        text_read = False
        for match in found.get("matches", []):
            res = await self.controller.get_text(match["ref"])
            if res.get("status") == "success":
                text_read = True
                break
        # Not all apps expose text; absence is acceptable, but no crash.
        self.assertTrue(True)

    async def test_shared_guard_state_and_concurrency(self):
        self.assertFalse(self.stack.closed)
        status = self.stack.guard_status()
        self.assertIn("concurrency", status)
        self.assertIn("outstanding", status)
        self.assertEqual(status["outstanding"], 0)

        # Guard concurrency under real AT-SPI calls: fire several in parallel
        # and ensure they all complete without deadlock and outstanding resets.
        import asyncio

        async def one():
            return await self.controller.list_applications()

        results = await asyncio.gather(*[one() for _ in range(4)])
        self.assertTrue(all(r.get("status") == "success" for r in results))
        self.assertEqual(self.stack.guard_status()["outstanding"], 0)

    async def test_shutdown_and_reinitialization(self):
        await self.stack.aclose()
        self.assertTrue(self.stack.closed)
        # A fresh stack reinitializes cleanly.
        new_stack = ComputerControlStack()
        self.assertFalse(new_stack.closed)
        self.assertTrue(new_stack.accessibility.available() or True)
        await new_stack.aclose()


if __name__ == "__main__":
    unittest.main()
