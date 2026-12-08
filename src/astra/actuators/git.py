"""
Git Control Actuator for Astra 2.0.

Provides controlled version control operations (status, diff, add, commit, push)
using non-shell argument vectors to prevent command injection.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, Optional

from astra.actuators.base import BaseActuator
from astra.security.gateway import validate_safe_path

logger = logging.getLogger(__name__)


class GitActuator(BaseActuator):
    """
    Actuator for local and remote Git repository management.
    """

    name: str = "git_control"

    ALLOWED_ACTIONS = {"status", "diff", "add", "commit", "push"}

    async def execute(self, tool_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Executes the specified Git operation."""
        repo_path_str = arguments.get("repo_path", "")
        action = arguments.get("action", "")
        message = arguments.get("message")
        remote = arguments.get("remote", "origin")
        branch = arguments.get("branch")

        if action not in self.ALLOWED_ACTIONS:
            return {
                "status": "error",
                "message": f"Action '{action}' is not in allowed Git actions: {sorted(self.ALLOWED_ACTIONS)}",
            }

        # Validate repository path
        repo_path = Path(repo_path_str).expanduser().resolve()
        is_safe, reason = validate_safe_path(repo_path)
        if not is_safe:
            return {"status": "error", "message": f"Repository path validation failed: {reason}"}

        if not (repo_path / ".git").exists() and not (repo_path / "HEAD").exists():
            return {"status": "error", "message": f"Path is not a valid git repository: {repo_path}"}

        if not shutil.which("git"):
            return {"status": "error", "message": "git binary not found on system."}

        # Build command vector
        cmd = ["git", "-C", str(repo_path)]
        if action == "status":
            cmd.extend(["status", "--short"])
        elif action == "diff":
            cmd.extend(["diff"])
        elif action == "add":
            cmd.extend(["add", "-A"])
        elif action == "commit":
            if not message:
                return {"status": "error", "message": "Commit message is required for git commit"}
            cmd.extend(["commit", "-m", str(message)])
        elif action == "push":
            cmd.extend(["push", remote])
            if branch:
                cmd.append(branch)

        loop = asyncio.get_running_loop()
        try:
            res = await loop.run_in_executor(
                None,
                lambda: subprocess.run(cmd, capture_output=True, text=True, timeout=20.0, check=False),
            )
            return {
                "status": "success" if res.returncode == 0 else "error",
                "action": action,
                "exit_code": res.returncode,
                "stdout": res.stdout.strip(),
                "stderr": res.stderr.strip(),
            }
        except subprocess.TimeoutExpired:
            return {"status": "timeout", "action": action, "message": "Git command timed out"}
        except Exception as e:
            return {"status": "error", "action": action, "message": f"Git operation failed: {e}"}
