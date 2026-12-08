"""
Unit tests for Astra 2.0 XDG Base Directory and Pydantic Settings System.
"""

import os
from pathlib import Path
import tempfile
import unittest

from astra.config.xdg import (
    get_cache_dir,
    get_config_dir,
    get_data_dir,
    get_runtime_dir,
    get_state_dir,
)
from astra.config.settings import (
    AstraSettings,
    load_settings,
    get_settings,
)


class TestConfigSystem(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        os.environ["XDG_CONFIG_HOME"] = str(self.root / "config")
        os.environ["XDG_DATA_HOME"] = str(self.root / "share")
        os.environ["XDG_STATE_HOME"] = str(self.root / "state")
        os.environ["XDG_CACHE_HOME"] = str(self.root / "cache")
        os.environ["XDG_RUNTIME_DIR"] = str(self.root / "run")
        (self.root / "run").mkdir(mode=0o700, parents=True, exist_ok=True)
        self._saved_env = {
            k: v for k, v in os.environ.items()
            if k.startswith("ASTRA_") or k in ("GROQ_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "OPENROUTER_API_KEY")
        }
        for k in self._saved_env:
            os.environ.pop(k, None)

    def tearDown(self):
        for var in ["XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME", "XDG_RUNTIME_DIR"]:
            os.environ.pop(var, None)
        for k in list(os.environ.keys()):
            if k.startswith("ASTRA_") or k in ("GROQ_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "OPENROUTER_API_KEY"):
                os.environ.pop(k, None)
        os.environ.update(self._saved_env)
        self.tmp.cleanup()

    def test_xdg_directories_created(self):
        config_dir = get_config_dir()
        data_dir = get_data_dir()
        state_dir = get_state_dir()
        cache_dir = get_cache_dir()
        runtime_dir = get_runtime_dir()

        self.assertTrue(config_dir.exists())
        self.assertTrue(data_dir.exists())
        self.assertTrue(state_dir.exists())
        self.assertTrue(cache_dir.exists())
        self.assertTrue(runtime_dir.exists())

        # Runtime dir should be restrictive 0700
        mode = oct(runtime_dir.stat().st_mode & 0o777)
        self.assertEqual(mode, "0o700")

    def test_default_settings_instantiation(self):
        settings = AstraSettings()
        self.assertEqual(settings.app_name, "Astra")
        self.assertEqual(settings.daemon.host, "127.0.0.1")
        self.assertEqual(settings.daemon.port, 8765)
        self.assertEqual(settings.ai.provider, "openai")
        self.assertTrue(settings.database.wal_mode)
        self.assertEqual(settings.security.challenge_ttl_seconds, 30)

        # Paths
        db_path = settings.get_db_path()
        self.assertTrue(str(db_path).endswith("astra.db"))

    def test_yaml_config_loading(self):
        yaml_path = self.root / "custom_config.yaml"
        yaml_path.write_text(
            """
app_name: "AstraCustom"
daemon:
  port: 9999
  log_level: "DEBUG"
ai:
  primary_model: "gpt-4o-latest"
security:
  challenge_ttl_seconds: 45
""",
            encoding="utf-8",
        )
        settings = load_settings(config_file=yaml_path)
        self.assertEqual(settings.app_name, "AstraCustom")
        self.assertEqual(settings.daemon.port, 9999)
        self.assertEqual(settings.daemon.log_level, "DEBUG")
        self.assertEqual(settings.ai.primary_model, "gpt-4o-latest")
        self.assertEqual(settings.security.challenge_ttl_seconds, 45)

    def test_environment_override(self):
        os.environ["ASTRA_PORT"] = "8888"
        os.environ["ASTRA_PRIMARY_MODEL"] = "claude-3-5-sonnet"
        try:
            settings = load_settings()
            self.assertEqual(settings.daemon.port, 8888)
            self.assertEqual(settings.ai.primary_model, "claude-3-5-sonnet")
        finally:
            del os.environ["ASTRA_PORT"]
            del os.environ["ASTRA_PRIMARY_MODEL"]
