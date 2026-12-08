"""Tests for the IDE & project agent actuator."""

from __future__ import annotations

from pathlib import Path
import tempfile
import time
import unittest

from astra.actuators.ide import IdeActuator, normalize_name
from astra.actuators.terminal import TerminalActuator
from astra.config.settings import IdeSettings


def make_project(root: Path, name: str, marker: str = "pyproject.toml") -> Path:
    project = root / name
    project.mkdir(parents=True)
    (project / marker).write_text("", encoding="utf-8")
    return project


class IdeActuatorTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "Projects"
        self.root.mkdir()
        self.project = make_project(self.root, "My Project")
        self.log = Path(self.tmp.name) / "editor.log"
        self.editor = Path(self.tmp.name) / "fake-editor"
        self.editor.write_text(
            "#!/bin/sh\nprintf '%s\\n' \"$@\" > " + str(self.log) + "\n",
            encoding="utf-8",
        )
        self.editor.chmod(0o755)
        self.actuator = IdeActuator(
            terminal=TerminalActuator(),
            roots=[self.root],
            editors={"fake": [str(self.editor)]},
            settings=IdeSettings(default_editor="fake", project_roots=[str(self.root)]),
        )

    def _read_log(self, timeout: float = 3.0) -> str:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.log.exists():
                text = self.log.read_text(encoding="utf-8")
                if text.strip():
                    return text
            time.sleep(0.05)
        return self.log.read_text(encoding="utf-8") if self.log.exists() else ""

    async def test_list_projects_finds_markers(self):
        result = await self.actuator.execute("ide_control", {"action": "list_projects"})
        self.assertEqual(result["status"], "success")
        names = [p["name"] for p in result["projects"]]
        self.assertIn("My Project", names)

    async def test_resolve_project_is_fuzzy(self):
        self.assertEqual(self.actuator.resolve_project("my project"), self.project.resolve())
        self.assertEqual(self.actuator.resolve_project("myproject"), self.project.resolve())
        self.assertIsNone(self.actuator.resolve_project("does-not-exist"))

    async def test_open_project_launches_chosen_editor(self):
        result = await self.actuator.execute(
            "ide_control",
            {"action": "open_project", "project": "my project", "ide": "fake"},
        )
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["project"], "My Project")
        self.assertEqual(result["ide"], "fake-editor")

        logged = self._read_log()
        self.assertIn(str(self.project.resolve()), logged)

    async def test_open_file_launches_editor_with_path(self):
        target = self.project / "main.py"
        target.write_text("print('hi')\n", encoding="utf-8")
        result = await self.actuator.execute(
            "ide_control",
            {"action": "open_file", "path": str(target)},
        )
        self.assertEqual(result["status"], "success")
        self.assertIn(str(target.resolve()), self._read_log())

    async def test_run_command_inside_project(self):
        result = await self.actuator.execute(
            "ide_control",
            {
                "action": "run_command",
                "project": "my project",
                "command": "pwd && echo ide-agent-ok",
            },
        )
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["exit_code"], 0)
        self.assertIn("ide-agent-ok", result["stdout"])
        self.assertEqual(Path(result["working_directory"]), self.project.resolve())

    async def test_unknown_ide_reports_available_editors(self):
        result = await self.actuator.execute(
            "ide_control",
            {"action": "open_project", "project": "my project", "ide": "definitely-missing-ide"},
        )
        self.assertEqual(result["status"], "error")
        self.assertIn("not installed", result["message"])

    def test_editor_command_for_code_jumps_to_line(self):
        command = self.actuator.editor_command("code", self.project / "main.py", line=12)
        self.assertIsNotNone(command)
        self.assertTrue(command[0].endswith("code"))
        self.assertIn("-g", command)
        self.assertIn("main.py:12", command[-1])

    def test_normalize_name(self):
        self.assertEqual(normalize_name("My-Project_2"), "myproject2")


if __name__ == "__main__":
    unittest.main()
