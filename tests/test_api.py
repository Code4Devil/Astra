"""
Integration tests for Astra 2.0 FastAPI Service Boundary and Authentication.
"""

import asyncio
from pathlib import Path
import tempfile
import unittest

from httpx import ASGITransport, AsyncClient

from astra.api.app import create_app
from astra.config.settings import AstraSettings
from astra.core.lifecycle import DaemonLifecycleManager
from astra.core.security_token import generate_session_token, read_session_token
from astra.events.bus import AsyncEventBus
from astra.events.events import WindowChanged


class TestFastAPIBoundary(unittest.IsolatedAsyncioTestCase):

    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.token_path = Path(self.tmp.name) / "session.token"
        self.db_path = Path(self.tmp.name) / "test_api.db"

        self.settings = AstraSettings()
        self.settings.ai.api_key = "mock"
        self.bus = AsyncEventBus(max_queue_size=100)
        from astra.database.engine import create_database_engine
        from astra.memory.service import MemoryService
        self.db_engine = create_database_engine(self.db_path)
        self.memory_service = MemoryService(engine=self.db_engine, db_path=self.db_path)
        self.lifecycle = DaemonLifecycleManager(
            event_bus=self.bus,
            settings=self.settings,
            token_path=self.token_path,
            memory_service=self.memory_service,
        )

        self.app = create_app(lifecycle=self.lifecycle, settings=self.settings)
        await self.lifecycle.startup()

        self.token = read_session_token(self.token_path)
        self.auth_headers = {"Authorization": f"Bearer {self.token}"}
        self.transport = ASGITransport(app=self.app)

    async def asyncTearDown(self):
        await self.lifecycle.shutdown()
        await self.db_engine.dispose()
        self.tmp.cleanup()

    async def test_root_endpoint_public(self):
        async with AsyncClient(transport=self.transport, base_url="http://test") as client:
            resp = await client.get("/")
            self.assertEqual(resp.status_code, 200)
            data = resp.json()
            self.assertEqual(data["app"], "Astra")
            self.assertEqual(data["version"], "2.0.0")

    async def test_health_unauthorized_without_token(self):
        async with AsyncClient(transport=self.transport, base_url="http://test") as client:
            resp = await client.get("/api/v2/system/health")
            self.assertEqual(resp.status_code, 401)

    async def test_health_unauthorized_with_invalid_token(self):
        async with AsyncClient(transport=self.transport, base_url="http://test") as client:
            headers = {"Authorization": "Bearer bad_secret_token_12345"}
            resp = await client.get("/api/v2/system/health", headers=headers)
            self.assertEqual(resp.status_code, 401)

    async def test_health_authorized_with_valid_token(self):
        async with AsyncClient(transport=self.transport, base_url="http://test") as client:
            resp = await client.get("/api/v2/system/health", headers=self.auth_headers)
            self.assertEqual(resp.status_code, 200)
            data = resp.json()
            self.assertEqual(data["status"], "healthy")
            self.assertTrue(data["event_bus_running"])
            self.assertEqual(data["llm_provider"], "openai")
            self.assertIn("gpt-4o", data["primary_model"])

    async def test_metrics_endpoint(self):
        async with AsyncClient(transport=self.transport, base_url="http://test") as client:
            resp = await client.get("/api/v2/system/metrics", headers=self.auth_headers)
            self.assertEqual(resp.status_code, 200)
            data = resp.json()
            self.assertIn("diagnostics", data)
            self.assertIn("dead_letters_count", data)

    async def test_events_sse_stream(self):
        """Verify that published internal bus events are streamed via SSE to connected clients."""
        # Pre-publish an event to test streaming/capture
        event = WindowChanged(window_class="code", title="VS Code", workspace_id=2)
        await self.bus.publish(event)
        await self.bus.wait_idle()

        headers = {**self.auth_headers, "Last-Event-ID": "0"}
        async with AsyncClient(transport=self.transport, base_url="http://test") as client:
            resp = await client.get("/api/v2/events?max_events=1", headers=headers)
            self.assertEqual(resp.status_code, 200)
            self.assertIn("text/event-stream", resp.headers["content-type"])
            self.assertIn("event: window_changed", resp.text)
            self.assertIn("VS Code", resp.text)

    async def test_chat_completions(self):
        """Verify POST /api/v2/chat/completions triggers reasoning and tool actions."""
        # Configure mock provider
        self.app.state.reasoning_engine.provider.api_key = "mock"

        async with AsyncClient(transport=self.transport, base_url="http://test") as client:
            resp = await client.post(
                "/api/v2/chat/completions",
                json={"prompt": "Please adjust volume to 50%"},
                headers=self.auth_headers,
            )
            self.assertEqual(resp.status_code, 200)
            data = resp.json()
            self.assertEqual(data["role"], "assistant")
            self.assertEqual(len(data["tool_calls_executed"]), 1)
            self.assertEqual(data["tool_calls_executed"][0]["tool"], "linux_media_control")

    async def test_security_challenges_and_emergency_stop_endpoints(self):
        async with AsyncClient(transport=self.transport, base_url="http://test") as client:
            # 1. List challenges (currently empty)
            resp = await client.get("/api/v2/security/challenges", headers=self.auth_headers)
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.json(), [])

            # 2. Emergency stop endpoint
            stop_resp = await client.post("/api/v2/security/emergency_stop", headers=self.auth_headers)
            self.assertEqual(stop_resp.status_code, 200)
            data = stop_resp.json()
            self.assertEqual(data["status"], "emergency_stop_executed")

    async def test_screen_endpoints(self):
        """Verifies GET /api/v2/screen/context and POST /api/v2/screen/privacy."""
        async with AsyncClient(transport=self.transport, base_url="http://test") as client:
            ctx_resp = await client.get("/api/v2/screen/context", headers=self.auth_headers)
            self.assertEqual(ctx_resp.status_code, 200)
            ctx_data = ctx_resp.json()
            self.assertIn("active_window", ctx_data)
            self.assertIn("ocr_context", ctx_data)

            priv_resp = await client.post(
                "/api/v2/screen/privacy",
                json={"privacy_mode": True},
                headers=self.auth_headers,
            )
            self.assertEqual(priv_resp.status_code, 200)
            self.assertEqual(priv_resp.json()["indicator_status"], "shield_active")

    async def test_voice_endpoints(self):
        """Verifies POST /api/v2/voice/hotkey, /interrupt, and /tts."""
        async with AsyncClient(transport=self.transport, base_url="http://test") as client:
            hk_resp = await client.post(
                "/api/v2/voice/hotkey",
                json={"key": "Control_R", "state": "down"},
                headers=self.auth_headers,
            )
            self.assertEqual(hk_resp.status_code, 200)
            self.assertIn(hk_resp.json()["status"], ("recording_started", "holding_wait"))

            intr_resp = await client.post("/api/v2/voice/interrupt", headers=self.auth_headers)
            self.assertEqual(intr_resp.status_code, 200)

            tts_resp = await client.post(
                "/api/v2/voice/tts",
                json={"text": "Tests passing.", "play_system_audio": False},
                headers=self.auth_headers,
            )
            self.assertEqual(tts_resp.status_code, 200)
            self.assertIn("audio_path", tts_resp.json())

    async def test_companion_static_served_via_fastapi(self):
        """Verifies that FastAPI serves companion.html for the floating GTK overlay."""
        async with AsyncClient(transport=self.transport, base_url="http://test") as client:
            resp = await client.get("/companion.html")
            self.assertEqual(resp.status_code, 200)
            self.assertIn("Astra Floating AI Companion", resp.text)

    async def test_companion_run_memory_and_rolling_history(self):
        """Verifies /api/run maintains rolling multi-turn context and memory wiring."""
        async with AsyncClient(transport=self.transport, base_url="http://test") as client:
            # First turn: State user identity
            resp1 = await client.post("/api/run", json={"query": "My name is Kartik Grover"})
            self.assertEqual(resp1.status_code, 200)
            data1 = resp1.json()
            self.assertEqual(data1["status"], "success")

            # Check that rolling history has recorded the turn
            self.assertEqual(len(self.app.state.companion_history), 2)

            # Second turn: Query identity
            resp2 = await client.post("/api/run", json={"query": "What is my name?"})
            self.assertEqual(resp2.status_code, 200)
            self.assertEqual(len(self.app.state.companion_history), 4)

            # Check reset flag
            await client.post("/api/run", json={"query": "Hello", "reset_history": True})
            self.assertEqual(len(self.app.state.companion_history), 2)

    async def test_companion_run_stream_endpoint(self):
        """Verifies simultaneous SSE token streaming via /api/run/stream."""
        async with AsyncClient(transport=self.transport, base_url="http://test") as client:
            resp = await client.post(
                "/api/run/stream",
                json={"query": "Hello Astra", "speak": False},
            )
            self.assertEqual(resp.status_code, 200)
            self.assertIn("text/event-stream", resp.headers.get("content-type", ""))
            body = resp.text
            self.assertIn("event: token", body)
            self.assertIn("event: done", body)

    async def test_companion_events_stream_and_mode_switching(self):
        """Verifies /api/events SSE bridge and /api/mode endpoint."""
        async with AsyncClient(transport=self.transport, base_url="http://test") as client:
            # Mode switching
            m_resp = await client.post("/api/mode", json={"mode": "dictate"})
            self.assertEqual(m_resp.status_code, 200)
            self.assertEqual(m_resp.json()["mode"], "dictate")

            # Check mode GET
            g_resp = await client.get("/api/mode")
            self.assertEqual(g_resp.status_code, 200)
            self.assertEqual(g_resp.json()["mode"], "dictate")

            # Companion events stream
            ev_resp = await client.get("/api/events?max_events=0")
            self.assertEqual(ev_resp.status_code, 200)
            self.assertIn("text/event-stream", ev_resp.headers.get("content-type", ""))
