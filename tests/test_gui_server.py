"""
Unit tests for Astra Async GUI & Communication Server.
"""

import asyncio
import json
import urllib.request
import unittest

from astra.communication.server import AsyncGUIServer


class TestGUIServer(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        # Bind to port 0 to let OS allocate an available ephemeral port
        self.server = AsyncGUIServer(host="127.0.0.1", port=0)
        await self.server.start()
        # Retrieve actual port bound
        self.port = self.server.server.sockets[0].getsockname()[1]

    async def asyncTearDown(self):
        await self.server.stop()

    async def _fetch(self, path: str, method: str = "GET", data: bytes = None) -> tuple[int, str]:
        loop = asyncio.get_running_loop()
        url = f"http://127.0.0.1:{self.port}{path}"

        def _req():
            req = urllib.request.Request(
                url,
                data=data,
                headers={"Content-Type": "application/json"} if data else {},
                method=method
            )
            with urllib.request.urlopen(req, timeout=3.0) as resp:
                return resp.status, resp.read().decode("utf-8")

        return await loop.run_in_executor(None, _req)

    async def test_status_endpoint(self):
        status, text = await self._fetch("/api/status")
        self.assertEqual(status, 200)
        data = json.loads(text)
        self.assertEqual(data["status"], "operational")
        self.assertIn("capabilities", data)
        self.assertIn("llm_online", data)

    async def test_run_endpoint(self):
        payload = json.dumps({"query": "open browser and search for cachyos"}).encode("utf-8")
        status, text = await self._fetch("/api/run", method="POST", data=payload)
        self.assertEqual(status, 200)
        data = json.loads(text)
        self.assertEqual(data["domain"], "browser")
        self.assertEqual(data["action"], "search")

    async def test_static_html_served(self):
        status, text = await self._fetch("/")
        self.assertEqual(status, 200)
        self.assertIn("Astra — Personal AI Operating Runtime", text)
        self.assertIn("eye-canvas", text)


if __name__ == "__main__":
    unittest.main()
