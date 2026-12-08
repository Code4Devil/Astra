"""
Unit & integration tests for Astra 2.0 MemoryService (Hybrid Retrieval, 5 Tiers, Decay, Right to be Forgotten).
"""

from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest

from astra.database.engine import create_database_engine
from astra.memory.service import MemoryService


class TestMemoryService(unittest.IsolatedAsyncioTestCase):

    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "test_memory.db"
        self.engine = create_database_engine(db_path=self.db_path)
        self.memory = MemoryService(engine=self.engine, db_path=self.db_path)
        await self.memory.initialize()

    async def asyncTearDown(self):
        await self.engine.dispose()
        self.tmp.cleanup()

    async def test_remember_and_get_fact(self):
        fact = await self.memory.remember_fact(
            category="project",
            key="architecture_choice",
            content="Astra 2.0 uses SQLite with FTS5 and sqlite-vec for hybrid retrieval.",
            context_tags=["sqlite", "architecture", "fts5"],
            importance=1.5,
        )
        self.assertIsNotNone(fact.id)

        retrieved = await self.memory.get_fact(fact.id)
        self.assertIsNotNone(retrieved)
        self.assertEqual(retrieved.key, "architecture_choice")
        self.assertIn("sqlite", retrieved.context_tags)

    async def test_hybrid_retrieval_ranking(self):
        # Insert multiple facts
        f1 = await self.memory.remember_fact(
            category="project",
            key="pipewire_audio",
            content="PipeWire is used for zero-latency audio streaming and duplex playback.",
            context_tags=["audio", "pipewire"],
            importance=1.2,
        )
        f2 = await self.memory.remember_fact(
            category="project",
            key="hyprland_ipc",
            content="Hyprland IPC listener monitors window change events through socket2.",
            context_tags=["wayland", "hyprland", "window"],
            importance=1.0,
        )

        # Query matching pipewire
        results = await self.memory.recall_facts(query="PipeWire audio stream")
        self.assertGreater(len(results), 0)
        top = results[0]
        self.assertEqual(top.fact_id, f1.id)
        self.assertGreater(top.bm25_score, 0.0)
        self.assertGreater(top.vector_score, 0.0)
        self.assertGreater(top.score, 0.5)

    async def test_profile_and_working_memory(self):
        # Profile memory
        await self.memory.set_profile("editor", "Neovim")
        val = await self.memory.get_profile("editor")
        self.assertEqual(val, "Neovim")

        # Working memory
        await self.memory.add_working_context("current_branch", "feature/db-layer")
        branch = await self.memory.get_working_context("current_branch")
        self.assertEqual(branch, "feature/db-layer")

        # Clear working memory
        deleted_count = await self.memory.clear_working_memory()
        self.assertEqual(deleted_count, 1)
        self.assertIsNone(await self.memory.get_working_context("current_branch"))
        # Profile should remain intact
        self.assertEqual(await self.memory.get_profile("editor"), "Neovim")

    async def test_right_to_be_forgotten(self):
        await self.memory.remember_fact(
            category="project",
            key="secret_project_alpha",
            content="Project Alpha contains proprietary algorithms.",
            context_tags=["alpha", "confidential"],
        )
        await self.memory.remember_fact(
            category="project",
            key="project_beta",
            content="Project Beta is open source.",
            context_tags=["beta"],
        )

        # Confirm Alpha exists and ranks at the top
        res1 = await self.memory.recall_facts("Alpha")
        self.assertTrue(any(r.key == "secret_project_alpha" for r in res1))
        self.assertEqual(res1[0].key, "secret_project_alpha")

        # Command forget topic "Alpha"
        forgotten_count = await self.memory.forget_topic("Alpha")
        self.assertEqual(forgotten_count, 1)

        # Confirm Alpha is completely wiped
        res2 = await self.memory.recall_facts("Alpha")
        self.assertFalse(any(r.key == "secret_project_alpha" for r in res2))

        # Beta must still exist
        res3 = await self.memory.recall_facts("Beta")
        self.assertTrue(any(r.key == "project_beta" for r in res3))

    async def test_prune_decayed_facts_preserves_profile(self):
        # Profile fact
        await self.memory.remember_fact(
            category="profile",
            key="user_name",
            content="Kartik",
            importance=1.0,
        )
        # Stale working fact
        stale_fact = await self.memory.remember_fact(
            category="working",
            key="stale_var",
            content="Temporary buffer",
            importance=0.1,
        )

        # Artificially age the stale fact to 40 days ago
        old_date = datetime.now(timezone.utc) - timedelta(days=40)
        from astra.database.engine import async_session_scope
        from astra.database.models import MemoryFact
        from sqlalchemy import update

        async with async_session_scope(self.memory.session_factory) as session:
            await session.execute(
                update(MemoryFact)
                .where(MemoryFact.id == stale_fact.id)
                .values(last_accessed_at=old_date)
            )

        # Prune facts older than 30 days
        pruned_count = await self.memory.prune_decayed_facts(min_importance_threshold=0.15, max_age_days=30)
        self.assertEqual(pruned_count, 1)

        # Stale fact is gone
        self.assertIsNone(await self.memory.get_fact(stale_fact.id))
        # Profile fact is preserved
        self.assertIsNotNone(await self.memory.get_profile("user_name"))

    async def test_save_and_search_notes(self):
        """Verifies explicit personal notes saving, listing, and hybrid search."""
        note1 = await self.memory.save_note(
            title="Meeting with Alice",
            content="Discussed Q1 roadmap and migrating to Hyprland Wayland compositor.",
            tags=["alice", "roadmap"],
        )
        self.assertIsNotNone(note1.id)
        self.assertEqual(note1.category, "notes")

        note2 = await self.memory.save_note(
            title="Grocery List",
            content="Buy oat milk, coffee beans, and green apples.",
            tags=["shopping"],
        )

        # List notes
        all_notes = await self.memory.list_notes()
        self.assertEqual(len(all_notes), 2)
        # Newest first
        self.assertEqual(all_notes[0]["key"], "Grocery List")

        # Search notes
        search_res = await self.memory.search_notes("Hyprland roadmap")
        self.assertGreater(len(search_res), 0)
        self.assertEqual(search_res[0].key, "Meeting with Alice")

    async def test_update_and_delete_memory(self):
        """Verifies updating an existing memory and deleting specific facts."""
        fact = await self.memory.remember_fact(
            category="long_term",
            key="coffee_preference",
            content="Espresso with a dash of milk",
            importance=1.0,
        )

        # Update
        updated = await self.memory.update_memory(
            key_or_id="coffee_preference",
            content="Double espresso, black, no sugar",
            category="long_term",
        )
        self.assertIsNotNone(updated)
        self.assertEqual(updated.content, "Double espresso, black, no sugar")

        # Verify recall reflects update
        recalled = await self.memory.recall_facts("espresso black")
        self.assertGreater(len(recalled), 0)
        self.assertEqual(recalled[0].content, "Double espresso, black, no sugar")

        # Delete
        del_res = await self.memory.delete_memory(key="coffee_preference", category="long_term")
        self.assertTrue(del_res)
        self.assertIsNone(await self.memory.get_fact_by_key("long_term", "coffee_preference"))

    async def test_reasoning_memory_manage_tool_execution(self):
        """Verifies ReasoningEngine executes all memory_manage tool actions cleanly."""
        from unittest.mock import MagicMock
        from astra.brain.reasoning import ReasoningEngine

        engine = ReasoningEngine(
            llm_provider=MagicMock(),
            security_gateway=MagicMock(),
            memory_service=self.memory,
        )

        # 1. remember
        res_rem = await engine._handle_memory_manage(
            "memory_manage",
            {"action": "remember", "key": "favorite_editor", "content": "Visual Studio Code and Neovim", "category": "profile"},
        )
        self.assertEqual(res_rem["status"], "success")

        # 2. recall
        res_rec = await engine._handle_memory_manage(
            "memory_manage",
            {"action": "recall", "content": "favorite editor"},
        )
        self.assertEqual(res_rec["status"], "success")
        self.assertGreater(res_rec["count"], 0)

        # 3. save_note
        res_note = await engine._handle_memory_manage(
            "memory_manage",
            {"action": "save_note", "key": "Sprint Goal", "content": "Finish Phase 3 memory integration"},
        )
        self.assertEqual(res_note["status"], "success")
        self.assertEqual(res_note["title"], "Sprint Goal")

        # 4. search_notes
        res_s_note = await engine._handle_memory_manage(
            "memory_manage",
            {"action": "search_notes", "content": "Sprint Goal memory"},
        )
        self.assertEqual(res_s_note["status"], "success")
        self.assertEqual(res_s_note["count"], 1)

        # 5. list_notes
        res_l_note = await engine._handle_memory_manage(
            "memory_manage",
            {"action": "list_notes"},
        )
        self.assertEqual(res_l_note["status"], "success")
        self.assertGreaterEqual(res_l_note["count"], 1)

        # 6. update
        res_upd = await engine._handle_memory_manage(
            "memory_manage",
            {"action": "update", "key": "favorite_editor", "content": "Neovim only"},
        )
        self.assertEqual(res_upd["status"], "success")

        # 7. delete
        res_del = await engine._handle_memory_manage(
            "memory_manage",
            {"action": "delete", "key": "favorite_editor"},
        )
        self.assertEqual(res_del["status"], "success")
