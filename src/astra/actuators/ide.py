"""
IDE & Project Agent Actuator for Astra 2.0.

Works like a local coding agent on the user's real machine:
- Discovers projects under the user's project roots.
- Opens any project in the chosen IDE (VS Code, code-oss, Codium, Cursor, Zed,
  Micro, Vim, Neovim, IntelliJ, PyCharm, WebStorm, or the default handler).
- Opens files at a specific line in the chosen editor.
- Runs build/test/lint commands inside the project directory through the audited
  TerminalActuator, so file edits, inspections, and command runs all stay under
  Astra's security gateway.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
import re
import shutil
import subprocess
from typing import Any, Dict, List, Optional, Tuple

from astra.actuators.base import BaseActuator
from astra.actuators.terminal import TerminalActuator
from astra.config.settings import IdeSettings, get_settings

logger = logging.getLogger("astra.actuators.ide")

# Project markers that identify a directory as a real project rather than a folder.
PROJECT_MARKERS: Tuple[str, ...] = (
    ".git",
    "package.json",
    "pyproject.toml",
    "Cargo.toml",
    "go.mod",
    "pom.xml",
    "build.gradle",
    "CMakeLists.txt",
    "Makefile",
    "composer.json",
)

MARKER_PATTERNS: Tuple[str, ...] = ("*.sln", "*.csproj", "*.xcodeproj")

# IDE aliases mapped to candidate executables, in preference order.
EDITOR_COMMANDS: Dict[str, List[str]] = {
    "code": ["code"],
    "vs code": ["code"],
    "vscode": ["code"],
    "visual studio code": ["code"],
    "code-oss": ["code-oss"],
    "codium": ["codium"],
    "vscodium": ["codium"],
    "cursor": ["cursor"],
    "zed": ["zed"],
    "micro": ["micro"],
    "vim": ["vim"],
    "nvim": ["nvim"],
    "neovim": ["nvim"],
    "intellij": ["idea"],
    "idea": ["idea"],
    "pycharm": ["pycharm"],
    "webstorm": ["webstorm"],
    "sublime": ["subl"],
    "subl": ["subl"],
    "default": ["xdg-open"],
    "file manager": ["xdg-open"],
}

# Editors that accept `-g file:line` to jump straight to a line.
GOTO_LINE_EDITORS = {"code", "code-oss", "cursor", "zed", "subl", "codium"}
# Editors that accept `+<line>` before the file path.
PLUS_LINE_EDITORS = {"micro", "vim", "nvim"}


def normalize_name(value: str) -> str:
    """Normalizes a project/IDE name for fuzzy matching."""
    return re.sub(r"[^a-z0-9]+", "", value.lower())


class IdeActuator(BaseActuator):
    """Opens projects/files in IDEs and runs project commands."""

    name: str = "ide_control"

    def __init__(
        self,
        terminal: Optional[TerminalActuator] = None,
        roots: Optional[List[Path]] = None,
        editors: Optional[Dict[str, List[str]]] = None,
        settings: Optional[IdeSettings] = None,
    ) -> None:
        self.terminal = terminal or TerminalActuator()
        self.settings = settings or get_settings().ide
        self.roots = [Path(r).expanduser() for r in (roots or self.settings.project_roots)]
        self.editors = dict(EDITOR_COMMANDS)
        if editors:
            self.editors.update(editors)

    # -------------------------------------------------------------------------
    # Project discovery
    # -------------------------------------------------------------------------

    @staticmethod
    def _is_project(path: Path) -> bool:
        """True when the directory carries a recognizable project marker."""
        if not path.is_dir():
            return False
        for marker in PROJECT_MARKERS:
            if (path / marker).exists():
                return True
        for pattern in MARKER_PATTERNS:
            try:
                if any(path.glob(pattern)):
                    return True
            except Exception:
                pass
        return False

    def list_projects(self, limit: int = 200) -> List[Dict[str, Any]]:
        """Returns every project discovered under the configured roots."""
        seen: set[str] = set()
        projects: List[Dict[str, Any]] = []
        for root in self.roots:
            if not root.is_dir():
                continue
            candidates = [root]
            try:
                candidates.extend(sorted(p for p in root.iterdir() if p.is_dir()))
            except Exception as e:
                logger.debug("Could not list %s: %s", root, e)
                continue
            for candidate in candidates:
                if candidate == Path.home():
                    continue
                if self._is_project(candidate):
                    key = str(candidate.resolve())
                    if key in seen:
                        continue
                    seen.add(key)
                    projects.append(
                        {
                            "name": candidate.name,
                            "path": key,
                            "root": str(root),
                        }
                    )
                if len(projects) >= limit:
                    return projects
        return projects

    def resolve_project(self, query: str) -> Optional[Path]:
        """Resolves a spoken project name (or explicit path) to a real directory."""
        if not query:
            return None
        candidate = Path(query).expanduser()
        if candidate.is_dir():
            return candidate.resolve()

        wanted = normalize_name(query)
        projects = self.list_projects()
        if not projects:
            return None

        scored: List[Tuple[int, Dict[str, Any]]] = []
        for project in projects:
            name = normalize_name(project["name"])
            if name == wanted:
                scored.append((0, project))
            elif name.startswith(wanted) or wanted.startswith(name):
                scored.append((1, project))
            elif wanted in name or name in wanted:
                scored.append((2, project))
            elif all(part in name for part in re.split(r"[\s_-]+", query.lower()) if part):
                scored.append((3, project))
        if not scored:
            return None
        scored.sort(key=lambda item: item[0])
        return Path(scored[0][1]["path"])

    # -------------------------------------------------------------------------
    # Editor commands
    # -------------------------------------------------------------------------

    def editor_command(self, ide: Optional[str], path: Path, line: Optional[int] = None) -> Optional[List[str]]:
        """Builds the executable command that opens `path` in the requested IDE."""
        key = (ide or self.settings.default_editor or "code").strip().lower()
        candidates = self.editors.get(key)
        if not candidates:
            # Allow partial IDE names, e.g. "vs code" or "visual studio code".
            for name, cmds in self.editors.items():
                if key and (key in name or name in key):
                    candidates = cmds
                    break
        if not candidates:
            return None

        binary = None
        for candidate in candidates:
            found = shutil.which(candidate)
            if found:
                binary = found
                break
        if not binary:
            return None

        editor_key = Path(binary).name.lower()
        command = [binary]
        if line:
            if editor_key in GOTO_LINE_EDITORS or key in ("code", "vs code", "vscode", "cursor", "zed", "code-oss", "sublime"):
                command.extend(["-g", f"{path}:{line}"])
                return command
            if editor_key in PLUS_LINE_EDITORS or key in ("micro", "vim", "nvim"):
                command.extend([f"+{line}", str(path)])
                return command
        command.append(str(path))
        return command

    # -------------------------------------------------------------------------
    # Actions
    # -------------------------------------------------------------------------

    async def execute(self, tool_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        action = str(arguments.get("action") or "list_projects").strip().lower()
        try:
            if action == "list_projects":
                projects = self.list_projects()
                return {
                    "status": "success",
                    "action": action,
                    "count": len(projects),
                    "projects": projects,
                    "message": (
                        f"Found {len(projects)} project(s) under {', '.join(str(r) for r in self.roots)}."
                        if projects
                        else f"No projects found under {', '.join(str(r) for r in self.roots)}."
                    ),
                }
            if action in ("open_project", "open"):
                return self._open_project(arguments)
            if action in ("open_file", "open_file_at_line"):
                return self._open_file(arguments)
            if action in ("run_command", "run", "execute"):
                return await self._run_command(arguments)
            return {
                "status": "error",
                "message": (
                    f"Unknown IDE action '{action}'. Supported: list_projects, "
                    "open_project, open_file, run_command."
                ),
            }
        except Exception as e:
            logger.error("IDE action '%s' failed: %s", action, e)
            return {"status": "error", "action": action, "message": f"IDE action failed: {e}"}

    def _open_project(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        query = str(arguments.get("project") or arguments.get("path") or "").strip()
        ide = arguments.get("ide")
        if not query:
            return {"status": "error", "action": "open_project", "message": "Name a project to open."}

        project = self.resolve_project(query)
        if not project:
            available = ", ".join(p["name"] for p in self.list_projects()[:8])
            return {
                "status": "error",
                "action": "open_project",
                "message": (
                    f"Could not find a project named '{query}'."
                    + (f" Known projects: {available}." if available else "")
                ),
            }

        command = self.editor_command(ide, project)
        if not command:
            return {
                "status": "error",
                "action": "open_project",
                "message": (
                    f"The requested IDE '{ide or self.settings.default_editor}' is not installed. "
                    "Available editors: "
                    + ", ".join(sorted({Path(shutil.which(c[0])).name for c in self.editors.values() if shutil.which(c[0])}))
                    + "."
                ),
            }

        proc = subprocess.Popen(
            command,
            start_new_session=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        logger.info("Opened project '%s' in %s (PID %d).", project.name, command[0], proc.pid)
        return {
            "status": "success",
            "action": "open_project",
            "project": project.name,
            "path": str(project),
            "ide": Path(command[0]).name,
            "command": command,
            "pid": proc.pid,
            "message": f"Opened project '{project.name}' in {Path(command[0]).name}.",
        }

    def _open_file(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        raw_path = str(arguments.get("path") or arguments.get("file") or "").strip()
        if not raw_path:
            return {"status": "error", "action": "open_file", "message": "Provide a file path to open."}

        path = Path(raw_path).expanduser()
        if not path.is_absolute():
            project = self.resolve_project(str(arguments.get("project") or ""))
            if project:
                path = project / raw_path
        path = path.resolve()
        if not path.exists():
            return {
                "status": "error",
                "action": "open_file",
                "message": f"File '{path}' does not exist.",
            }

        line_raw = arguments.get("line")
        line = int(line_raw) if line_raw else None
        command = self.editor_command(arguments.get("ide"), path, line=line)
        if not command:
            return {
                "status": "error",
                "action": "open_file",
                "message": f"The requested IDE '{arguments.get('ide') or self.settings.default_editor}' is not installed.",
            }

        proc = subprocess.Popen(
            command,
            start_new_session=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return {
            "status": "success",
            "action": "open_file",
            "path": str(path),
            "line": line,
            "ide": Path(command[0]).name,
            "command": command,
            "pid": proc.pid,
            "message": f"Opened {path.name}{f' at line {line}' if line else ''} in {Path(command[0]).name}.",
        }

    async def _run_command(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        command = str(arguments.get("command") or "").strip()
        if not command:
            return {"status": "error", "action": "run_command", "message": "Provide a command to run."}

        work_dir = arguments.get("working_directory") or arguments.get("path")
        project = None
        if not work_dir and arguments.get("project"):
            project = self.resolve_project(str(arguments["project"]))
            work_dir = str(project) if project else None
        if work_dir:
            work_dir = str(Path(work_dir).expanduser().resolve())

        result = await self.terminal.execute(
            "terminal_execute",
            {
                "command": command,
                "working_directory": work_dir,
                "timeout_seconds": float(arguments.get("timeout_seconds") or 60.0),
            },
        )
        result["action"] = "run_command"
        result["project"] = project.name if project else (Path(work_dir).name if work_dir else None)
        result["working_directory"] = work_dir
        return result
