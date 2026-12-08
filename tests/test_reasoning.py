"""
Unit & integration tests for Astra 2.0 Reasoning Engine & AI Provider Tool Calling.
"""

import asyncio
from pathlib import Path
import tempfile
import unittest

from astra.brain.providers.openai_provider import OpenAIProvider
from astra.brain.reasoning import ReasoningEngine
from astra.config.settings import AstraSettings
from astra.database.engine import create_database_engine, init_database
from astra.events.bus import AsyncEventBus
from astra.events.events import SecurityChallengeIssued
from astra.memory.service import MemoryService
from astra.security.audit import AuditLogger
from astra.security.gateway import SecurityGateway


class TestReasoningEngine(unittest.IsolatedAsyncioTestCase):

    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.workspace = Path(self.tmp.name) / "workspace"
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.db_path = Path(self.tmp.name) / "reasoning_test.db"

        self.settings = AstraSettings()
        self.settings.security.workspace_root = str(self.workspace)
        self.settings.security.allowed_directories = [str(self.workspace), "/tmp"]

        self.bus = AsyncEventBus(max_queue_size=50)
        await self.bus.start()

        self.db_engine = create_database_engine(db_path=self.db_path)
        await init_database(self.db_engine, db_path=self.db_path)

        self.memory = MemoryService(engine=self.db_engine, db_path=self.db_path)
        self.audit = AuditLogger(session_factory=self.memory.session_factory)
        self.gateway = SecurityGateway(event_bus=self.bus, settings=self.settings)

        self.provider = OpenAIProvider(api_key="mock")

        self.engine = ReasoningEngine(
            llm_provider=self.provider,
            security_gateway=self.gateway,
            memory_service=self.memory,
            audit_logger=self.audit,
        )

    async def asyncTearDown(self):
        await self.bus.stop(timeout=1.0)
        await self.db_engine.dispose()
        self.tmp.cleanup()

    async def test_reasoning_turn_with_tier_0_tool(self):
        """Mock LLM requests volume adjustment (Tier 0). Auto-approved and executed."""
        executed_calls = []

        def mock_media_actuator(tool_name: str, args: dict):
            executed_calls.append((tool_name, args))
            return {"status": "volume_updated", "level": args.get("value")}

        self.engine.register_tool_executor("linux_media_control", mock_media_actuator)

        turn = await self.engine.execute_turn("Please adjust volume to 50%")
        self.assertEqual(len(executed_calls), 1)
        self.assertEqual(executed_calls[0][0], "linux_media_control")
        self.assertEqual(executed_calls[0][1]["value"], "50%")

        # Verify tool was reported in turn result
        self.assertEqual(len(turn["tool_calls_executed"]), 1)
        self.assertEqual(turn["tool_calls_executed"][0]["status"], "success")

    async def test_reasoning_turn_with_tier_2_approved_challenge(self):
        """Mock LLM requests file deletion (Tier 2). Suspends for approval, then completes."""
        issued = []
        self.bus.subscribe(SecurityChallengeIssued, lambda ev: issued.append(ev))

        # Background resolution worker
        async def _auto_approver():
            for _ in range(50):
                if issued:
                    ch = issued[0]
                    self.gateway.resolve_challenge(ch.challenge_id, approved=True, nonce=ch.nonce)
                    return
                await asyncio.sleep(0.02)

        approver_task = asyncio.create_task(_auto_approver())

        turn = await self.engine.execute_turn("Please delete file /tmp/test_delete.txt")
        await approver_task

        self.assertEqual(len(turn["tool_calls_executed"]), 1)
        exec_record = turn["tool_calls_executed"][0]
        self.assertEqual(exec_record["tool"], "filesystem_delete")
        self.assertEqual(exec_record["status"], "success")

    async def test_security_violation_stops_execution(self):
        """Adversarial/hallucinated call targeting forbidden root is stopped before actuator."""
        # Directly call gateway with forbidden path
        approved, reason = await self.gateway.evaluate_and_authorize(
            tool_name="filesystem_read",
            arguments={"path": "/etc/shadow", "start_line": 1},
        )
        self.assertFalse(approved)
        self.assertIn("forbidden directory", reason)

    async def test_user_profile_grounding_and_recall(self):
        """Verifies that profile facts are seeded and grounded in prompt."""
        await self.memory.seed_default_profile(user_name="Kartik Grover")
        profile_facts = await self.memory.get_profile_facts()
        self.assertTrue(any(f.key == "user_name" and f.content == "Kartik Grover" for f in profile_facts))

        turn = await self.engine.execute_turn("Who am I?")
        self.assertIn("content", turn)

    async def test_auto_extract_facts_persists_identity_and_directives(self):
        """Verifies conversational memory extraction for user name and directives."""
        # Statement: My name is Kartik Grover
        await self.engine.execute_turn("Hello, my name is Kartik Grover")
        stored_name = await self.memory.get_profile("user_name")
        self.assertEqual(stored_name, "Kartik Grover")

        # Statement: Remember that I prefer neovim
        await self.engine.execute_turn("Remember that I prefer neovim for coding")
        facts = await self.memory.recall_facts("neovim")
        self.assertTrue(len(facts) > 0)
        self.assertIn("neovim", facts[0].content.lower())

    async def test_memory_manage_tool_execution(self):
        """Verifies direct execution of the memory_manage tool."""
        res = await self.engine._handle_memory_manage(
            "memory_manage",
            {"action": "remember", "category": "profile", "key": "favorite_food", "content": "Pizza"},
        )
        self.assertEqual(res["status"], "success")

        val = await self.memory.get_profile("favorite_food")
        self.assertEqual(val, "Pizza")

        # Test recall action
        rec = await self.engine._handle_memory_manage(
            "memory_manage",
            {"action": "recall", "category": "profile", "content": "Pizza"},
        )
        self.assertEqual(rec["status"], "success")
        self.assertTrue(len(rec["results"]) > 0)

        # Test forget action
        fgt = await self.engine._handle_memory_manage(
            "memory_manage",
            {"action": "forget", "key": "favorite_food"},
        )
        self.assertEqual(fgt["status"], "success")
        self.assertEqual(fgt["deleted_count"], 1)

    async def test_screen_inspect_tool_execution(self):
        """Verifies screen_inspect tool execution and grounding."""
        from unittest.mock import AsyncMock, MagicMock
        mock_screen_engine = MagicMock()
        mock_screen_engine.get_recent_context_text.return_value = "[VS Code]: Editing Astra reasoning.py"
        mock_rec = MagicMock(window_class="code", extracted_text="Editing Astra reasoning.py", is_sensitive=False)
        mock_screen_engine.process_screen_change = AsyncMock(return_value=mock_rec)
        mock_screen_engine.get_latest_context.return_value = mock_rec

        self.engine.screen_engine = mock_screen_engine

        # Test inspect_screen action
        inspect_res = await self.engine._handle_screen_inspect("screen_inspect", {"action": "inspect_screen"})
        self.assertEqual(inspect_res["status"], "success")
        self.assertIn("reasoning.py", inspect_res["screen_text"])

        # Test read_recent_ocr action
        recent_res = await self.engine._handle_screen_inspect("screen_inspect", {"action": "read_recent_ocr"})
        self.assertEqual(recent_res["status"], "success")
        self.assertIn("VS Code", recent_res["screen_text"])

    async def test_persistent_conversation_memory(self):
        """Verifies multi-turn conversation memory persistence and recall across turns."""
        self.engine.clear_history()
        self.assertEqual(len(self.engine.get_recent_history()), 0)

        # Turn 1
        await self.engine.execute_turn("What is the capital of France?")
        history = self.engine.get_recent_history()
        self.assertEqual(len(history), 2)
        self.assertEqual(history[0]["role"], "user")
        self.assertEqual(history[0]["content"], "What is the capital of France?")
        self.assertEqual(history[1]["role"], "assistant")

        # Turn 2
        await self.engine.execute_turn("Tell me a famous landmark there.")
        history2 = self.engine.get_recent_history()
        self.assertEqual(len(history2), 4)

        # Verify disk persistence file exists
        self.assertTrue(self.engine.history_file.exists())

        # Create a new engine instance pointing to the same file
        new_engine = ReasoningEngine(
            llm_provider=self.provider,
            security_gateway=self.gateway,
            memory_service=self.memory,
        )
        new_history = new_engine.get_recent_history()
        self.assertEqual(len(new_history), 4)
        self.assertEqual(new_history[0]["content"], "What is the capital of France?")
