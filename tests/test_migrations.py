"""
Integration tests for Astra 2.0 Alembic Database Migrations.
"""

import os
from pathlib import Path
import sqlite3
import tempfile
import unittest

from alembic import command
from alembic.config import Config


class TestDatabaseMigrations(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "alembic_test.db"
        self.alembic_ini = Path(__file__).resolve().parent.parent / "alembic.ini"
        self.cfg = Config(str(self.alembic_ini))
        self.db_url = f"sqlite+aiosqlite:///{self.db_path}"
        self.cfg.set_main_option("sqlalchemy.url", self.db_url)
        os.environ["ASTRA_DB_URL"] = self.db_url

    def tearDown(self):
        os.environ.pop("ASTRA_DB_URL", None)
        self.tmp.cleanup()

    def _get_tables(self) -> set[str]:
        if not self.db_path.exists():
            return set()
        conn = sqlite3.connect(str(self.db_path))
        cursor = conn.cursor()
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table'")
        tables = {row[0] for row in cursor.fetchall()}
        conn.close()
        return tables

    def test_upgrade_and_downgrade_cycle(self):
        # 1. Upgrade to head
        command.upgrade(self.cfg, "head")

        tables = self._get_tables()
        expected = {"users", "projects", "tasks", "memory_facts", "reminders", "audit_logs", "alembic_version"}
        self.assertTrue(expected.issubset(tables), f"Missing tables: {expected - tables}")

        # 2. Downgrade back to base
        command.downgrade(self.cfg, "base")
        tables_after_down = self._get_tables()
        self.assertNotIn("users", tables_after_down)
        self.assertNotIn("memory_facts", tables_after_down)

        # 3. Upgrade to head again
        command.upgrade(self.cfg, "head")
        tables_reup = self._get_tables()
        self.assertTrue(expected.issubset(tables_reup))
