"""
Unit tests for Astra 2.0 Database Layer (SQLAlchemy 2.0, SQLite WAL, FTS5, Backup).
"""

import asyncio
from pathlib import Path
import tempfile
import unittest

from sqlalchemy import select

from astra.database.engine import (
    async_session_scope,
    create_database_engine,
    get_session_factory,
    init_database,
)
from astra.database.models import MemoryFact, Project, Task, User
from astra.database.fts import search_memory_facts_fts
from astra.database.backup import backup_database, rotate_backups
import aiosqlite


class TestDatabaseLayer(unittest.IsolatedAsyncioTestCase):

    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "test_astra.db"
        self.engine = create_database_engine(db_path=self.db_path)
        self.session_factory = get_session_factory(self.engine)
        await init_database(self.engine, db_path=self.db_path)

    async def asyncTearDown(self):
        await self.engine.dispose()
        self.tmp.cleanup()

    async def test_relational_crud_and_cascade(self):
        async with async_session_scope(self.session_factory) as session:
            user = User(username="alice", display_name="Alice Developer")
            session.add(user)
            await session.flush()

            project = Project(user_id=user.id, name="Astra-Core", description="Core OS AI Layer")
            session.add(project)
            await session.flush()

            task = Task(project_id=project.id, title="Implement Database Models", status="in_progress")
            session.add(task)
            await session.flush()

            self.assertIsNotNone(task.id)
            self.assertEqual(task.status, "in_progress")

        # Verify query
        async with async_session_scope(self.session_factory) as session:
            stmt = select(Project).where(Project.name == "Astra-Core")
            res = (await session.execute(stmt)).scalar_one()
            self.assertEqual(res.name, "Astra-Core")

            # Cascade delete user -> should delete project and task
            user_stmt = select(User).where(User.username == "alice")
            u = (await session.execute(user_stmt)).scalar_one()
            await session.delete(u)

        # Confirm cascade deleted
        async with async_session_scope(self.session_factory) as session:
            p_res = (await session.execute(select(Project).where(Project.name == "Astra-Core"))).scalar_one_or_none()
            self.assertIsNone(p_res)
            t_res = (await session.execute(select(Task).where(Task.title == "Implement Database Models"))).scalar_one_or_none()
            self.assertIsNone(t_res)

    async def test_fts5_triggers_and_search(self):
        # 1. Insert a memory fact via SQLAlchemy
        fact_id = None
        async with async_session_scope(self.session_factory) as session:
            fact = MemoryFact(
                category="project",
                key="db_pragmas",
                content="SQLite busy_timeout is set to 5000ms in WAL mode.",
                context_tags=["sqlite", "wal", "timeout"],
                importance=1.5,
            )
            session.add(fact)
            await session.flush()
            fact_id = fact.id

        self.assertIsNotNone(fact_id)

        # 2. Check that FTS5 trigger synchronized the fact into memory_facts_fts
        async with aiosqlite.connect(str(self.db_path)) as raw_conn:
            # Exact search on "busy_timeout"
            matches = await search_memory_facts_fts(raw_conn, "busy_timeout")
            self.assertEqual(len(matches), 1)
            self.assertEqual(matches[0][0], fact_id)
            self.assertGreater(matches[0][1], 0.0)

            # Prefix search on "SQLi*"
            matches2 = await search_memory_facts_fts(raw_conn, "sqlite")
            self.assertEqual(len(matches2), 1)
            self.assertEqual(matches2[0][0], fact_id)

        # 3. Delete memory fact -> check FTS5 trigger removes it
        async with async_session_scope(self.session_factory) as session:
            f = (await session.execute(select(MemoryFact).where(MemoryFact.id == fact_id))).scalar_one()
            await session.delete(f)

        async with aiosqlite.connect(str(self.db_path)) as raw_conn:
            matches_after_delete = await search_memory_facts_fts(raw_conn, "busy_timeout")
            self.assertEqual(len(matches_after_delete), 0)

    async def test_online_backup_and_rotation(self):
        # Insert record so db is not empty
        async with async_session_scope(self.session_factory) as session:
            user = User(username="bob", display_name="Bob User")
            session.add(user)

        backup_dir = Path(self.tmp.name) / "backups"
        backup_file = backup_database(self.db_path, backup_dir=backup_dir)

        self.assertTrue(backup_file.exists())
        self.assertGreater(backup_file.stat().st_size, 0)

        # Create dummy backups to test rotation
        for i in range(5):
            dummy = backup_dir / f"astra_backup_2026010{i}_000000.db"
            dummy.write_text("dummy")

        # Total backups is 6. With max_keep=3, 3 should be rotated out
        pruned = rotate_backups(backup_dir, max_keep=3)
        self.assertEqual(len(pruned), 3)
        remaining = list(backup_dir.glob("astra_backup_*.db"))
        self.assertEqual(len(remaining), 3)
