"""
Automated Unit and Integration Tests for Astra 2.0 Actuators.
"""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from astra.actuators.app_launcher import AppLauncherActuator
from astra.actuators.filesystem import FilesystemActuator
from astra.actuators.git import GitActuator
from astra.actuators.hyprland import HyprlandActuator
from astra.actuators.registry import ActuatorRegistry
from astra.actuators.system import SystemActuator
from astra.actuators.terminal import TerminalActuator
from astra.brain.providers.base import BaseLLMProvider, LLMResponse, ToolCall
from astra.brain.reasoning import ReasoningEngine
from astra.security.emergency_stop import EmergencyStopManager
from astra.security.gateway import SecurityGateway


class TestActuators(unittest.IsolatedAsyncioTestCase):
    """Verifies actuator safety boundaries, automated backups, and execution flows."""

    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp.name)

    async def asyncTearDown(self):
        self.tmp.cleanup()

    # --- Filesystem Actuator Tests ---

    async def test_filesystem_read_and_line_bounds(self):
        """Verifies reading files within safe user workspace and line range slicing."""
        test_file = self.tmp_path / "sample.txt"
        test_file.write_text("Line 1\nLine 2\nLine 3\nLine 4\nLine 5\n", encoding="utf-8")

        actuator = FilesystemActuator()
        res = await actuator.execute(
            "filesystem_read",
            {"path": str(test_file), "start_line": 2, "end_line": 4},
        )

        self.assertEqual(res["status"], "success")
        self.assertEqual(res["content"], "Line 2\nLine 3\nLine 4\n")
        self.assertEqual(res["total_lines"], 5)

    async def test_filesystem_read_forbidden_path_denied(self):
        """Ensures traversal to forbidden system paths is blocked."""
        actuator = FilesystemActuator()
        res = await actuator.execute("filesystem_read", {"path": "/etc/shadow"})
        self.assertEqual(res["status"], "error")
        self.assertIn("validation failed", res["message"])

    async def test_filesystem_write_with_automatic_backup(self):
        """Verifies file write creates a .bak backup when overwriting an existing file."""
        test_file = self.tmp_path / "config.json"
        test_file.write_text('{"version": 1}', encoding="utf-8")

        actuator = FilesystemActuator()
        res = await actuator.execute(
            "filesystem_write",
            {"path": str(test_file), "content": '{"version": 2}', "mode": "overwrite"},
        )

        self.assertEqual(res["status"], "success")
        self.assertIsNotNone(res["backup_path"])

        bak_file = Path(res["backup_path"])
        self.assertTrue(bak_file.exists())
        self.assertEqual(bak_file.read_text(encoding="utf-8"), '{"version": 1}')
        self.assertEqual(test_file.read_text(encoding="utf-8"), '{"version": 2}')

    async def test_filesystem_delete_with_backup(self):
        """Verifies file deletion creates a .bak file prior to unlinking."""
        test_file = self.tmp_path / "delete_me.txt"
        test_file.write_text("critical data", encoding="utf-8")

        actuator = FilesystemActuator()
        res = await actuator.execute(
            "filesystem_delete",
            {"path": str(test_file), "backup_first": True},
        )

        self.assertEqual(res["status"], "success")
        self.assertFalse(test_file.exists())
        self.assertIsNotNone(res["backup_path"])
        self.assertTrue(Path(res["backup_path"]).exists())

    # --- Hyprland Actuator Tests ---

    async def test_hyprland_dispatch_actions(self):
        """Verifies Hyprland window action command construction and validation."""
        actuator = HyprlandActuator()

        with patch("subprocess.run", return_value=MagicMock(returncode=0, stdout="ok", stderr="")):
            res = await actuator.execute(
                "hyprland_control",
                {"action": "focus", "target": "kitty"},
            )
            self.assertIn(res["status"], ("success", "simulated"))

        # Invalid action should be rejected immediately
        bad_res = await actuator.execute(
            "hyprland_control",
            {"action": "destroy_all_monitors", "target": "all"},
        )
        self.assertEqual(bad_res["status"], "error")
        self.assertIn("not in allowed actions", bad_res["message"])

    # --- System Actuator Tests ---

    async def test_system_actuator_subsystems(self):
        """Verifies system control for volume, brightness, notification, and media."""
        actuator = SystemActuator()

        with patch("subprocess.run", return_value=MagicMock(returncode=0, stdout="ok", stderr="")):
            vol = await actuator.execute("linux_media_control", {"subsystem": "volume", "action": "set", "value": "60%"})
            self.assertIn(vol["status"], ("success", "simulated"))

            bright = await actuator.execute("linux_media_control", {"subsystem": "brightness", "action": "set", "value": "75%"})
            self.assertIn(bright["status"], ("success", "simulated"))

            notif = await actuator.execute("linux_media_control", {"subsystem": "notification", "action": "show", "value": "Hello"})
            self.assertIn(notif["status"], ("success", "simulated"))

    # --- Terminal Actuator Tests ---

    async def test_terminal_sanitized_environment_and_execution(self):
        """Verifies terminal command execution and strict API key environment scrubbing."""
        with patch.dict(os.environ, {"OPENAI_API_KEY": "sk-secret123", "MY_TOKEN": "secret-token"}):
            actuator = TerminalActuator()
            clean_env = actuator.sanitize_environment()
            self.assertNotIn("OPENAI_API_KEY", clean_env)
            self.assertNotIn("MY_TOKEN", clean_env)

            res = await actuator.execute(
                "terminal_execute",
                {
                    "command": "echo 'Hello Astra'",
                    "working_directory": str(self.tmp_path),
                    "timeout_seconds": 5.0,
                },
            )
            self.assertEqual(res["status"], "success")
            self.assertIn("Hello Astra", res["stdout"])

    async def test_terminal_timeout_handling(self):
        """Verifies timeout containment for runaway shell commands."""
        actuator = TerminalActuator()
        res = await actuator.execute(
            "terminal_execute",
            {
                "command": "sleep 2",
                "working_directory": str(self.tmp_path),
                "timeout_seconds": 0.5,
            },
        )
        self.assertEqual(res["status"], "timeout")

    async def test_terminal_execute_without_working_directory(self):
        """Verifies terminal_execute works when working_directory is omitted or None."""
        actuator = TerminalActuator()
        res = await actuator.execute(
            "terminal_execute",
            {"command": "echo 'No Workdir Specified'"},
        )
        self.assertEqual(res["status"], "success")
        self.assertIn("No Workdir Specified", res["stdout"])

    # --- App Launcher Actuator Tests ---

    async def test_app_launcher_actuator(self):
        """Verifies desktop application launcher resolution and process spawning."""
        actuator = AppLauncherActuator()

        with patch("subprocess.Popen", return_value=MagicMock(pid=99999)):
            res = await actuator.execute("app_launch", {"app_name": "spotify"})
            self.assertEqual(res["status"], "success")
            self.assertEqual(res["app_name"], "spotify")

            antigravity_res = await actuator.execute("app_launch", {"app_name": "antigravity"})
            self.assertEqual(antigravity_res["status"], "success")
            self.assertEqual(antigravity_res["app_name"], "antigravity")

    # --- Git Actuator Tests ---

    async def test_git_actuator_validation(self):
        """Verifies repository path safety and action validation."""
        actuator = GitActuator()

        # Non-git directory should be rejected
        res = await actuator.execute(
            "git_control",
            {"repo_path": str(self.tmp_path), "action": "status"},
        )
        self.assertEqual(res["status"], "error")
        self.assertIn("not a valid git repository", res["message"])

        # Disallowed action should be rejected
        bad_action = await actuator.execute(
            "git_control",
            {"repo_path": str(self.tmp_path), "action": "force_rebase_world"},
        )
        self.assertEqual(bad_action["status"], "error")

    # --- Registry & Reasoning Integration Tests ---

    async def test_registry_integration_with_reasoning_engine(self):
        """Verifies that ActuatorRegistry wires into ReasoningEngine and clears execution."""
        mock_provider = MagicMock(spec=BaseLLMProvider)
        mock_provider.name = "mock"

        # Step 1: LLM outputs a tool call to read a file
        test_file = self.tmp_path / "hello.txt"
        test_file.write_text("Astra 2.0 Actuator Ready", encoding="utf-8")

        mock_provider.generate_response.side_effect = [
            LLMResponse(
                content="",
                tool_calls=[
                    ToolCall(
                        id="call_read_1",
                        name="filesystem_read",
                        arguments={"path": str(test_file)},
                    )
                ],
            ),
            # Step 2: Final response after receiving tool output
            LLMResponse(content="I read the file: Astra 2.0 Actuator Ready"),
        ]

        gateway = SecurityGateway(event_bus=MagicMock())
        gateway.evaluate_and_authorize = AsyncMock(return_value=(True, "Auto-cleared Tier 0"))

        engine = ReasoningEngine(
            llm_provider=mock_provider,
            security_gateway=gateway,
        )

        registry = ActuatorRegistry()
        registry.register_all_with_engine(engine)

        turn_result = await engine.execute_turn("Read the hello file")
        self.assertEqual(turn_result["role"], "assistant")
        self.assertIn("Astra 2.0 Actuator Ready", turn_result["content"])
        self.assertEqual(len(turn_result["tool_calls_executed"]), 1)
        self.assertEqual(turn_result["tool_calls_executed"][0]["tool"], "filesystem_read")


if __name__ == "__main__":
    unittest.main()
