"""
Audited Terminal Command Actuator for Astra 2.0.

Provides controlled command-line execution:
- Sanitizes environment variables to prevent secret leakage.
- Enforces working directory safety validation.
- Isolates processes within dedicated process groups.
- Registers active processes with EmergencyStopManager for immediate kill switch protection.
- Enforces execution timeouts and limits output buffer sizes.
"""

from __future__ import annotations

import asyncio
import logging
import os
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, Optional

from astra.actuators.base import BaseActuator
from astra.config.settings import get_settings, is_full_system_access_enabled
from astra.security.emergency_stop import EmergencyStopManager
from astra.security.gateway import validate_safe_path

logger = logging.getLogger(__name__)

# Environment variable keys to strip from subprocess execution
FORBIDDEN_ENV_KEYS = {
    "OPENAI_API_KEY",
    "ASTRA_SECURITY_TOKEN",
    "AWS_SECRET_ACCESS_KEY",
    "AWS_ACCESS_KEY_ID",
    "GITHUB_TOKEN",
    "GH_TOKEN",
    "SLACK_BOT_TOKEN",
    "DATABASE_URL",
}


class TerminalActuator(BaseActuator):
    """
    Executes shell commands within an audited, isolated environment.
    """

    name: str = "terminal_execute"

    def __init__(self, emergency_stop: Optional[EmergencyStopManager] = None) -> None:
        self.emergency_stop = emergency_stop

    def sanitize_environment(self) -> Dict[str, str]:
        """Creates a scrubbed copy of os.environ with all API keys and secrets removed."""
        clean_env = dict(os.environ)
        for key in list(clean_env.keys()):
            if key in FORBIDDEN_ENV_KEYS or "KEY" in key or "SECRET" in key or "TOKEN" in key:
                clean_env.pop(key, None)

        # Ensure standard Linux user paths and snap/flatpak paths are present
        cur_path = clean_env.get("PATH", "")
        extra_paths = [
            str(Path.home() / ".local" / "bin"),
            "/var/lib/snapd/snap/bin",
            "/var/lib/flatpak/exports/bin",
            "/usr/local/bin",
            "/usr/bin",
            "/bin",
        ]
        path_parts = cur_path.split(":") if cur_path else []
        for ep in extra_paths:
            if ep not in path_parts:
                path_parts.append(ep)
        clean_env["PATH"] = ":".join(path_parts)
        return clean_env

    async def execute(self, tool_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Executes the specified command with safety guardrails."""
        command = arguments.get("command", "").strip()
        working_dir_str = arguments.get("working_directory") or os.getcwd()
        timeout_seconds = float(arguments.get("timeout_seconds", 30.0))

        if not command:
            return {"status": "error", "message": "Command cannot be empty"}

        unrestricted = is_full_system_access_enabled(get_settings().security)

        # 1. Validate working directory (skipped with full system access)
        work_dir = Path(working_dir_str).expanduser().resolve()
        if not work_dir.is_dir():
            work_dir = Path.home()
        elif not unrestricted:
            is_safe, reason = validate_safe_path(work_dir)
            if not is_safe:
                work_dir = Path.home()

        # 2. Sanitize environment (full access keeps the real environment so
        # authenticated tools like gh, git, and cloud CLIs work as Kartik's user)
        env = dict(os.environ) if unrestricted else self.sanitize_environment()

        # 3. Launch subprocess in independent session
        t_start = time.perf_counter()
        proc = None
        try:
            # We use standard subprocess.Popen inside a thread or asyncio subprocess to allow EmergencyStop tracking
            proc = await asyncio.create_subprocess_shell(
                command,
                cwd=str(work_dir),
                env=env,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                start_new_session=True,  # setsid so process group can be killed cleanly
            )

            if self.emergency_stop and hasattr(self.emergency_stop, "register_process"):
                # Register dummy object with pid for EmergencyStop kill switch
                self.emergency_stop.register_process(proc)

            stdout_bytes, stderr_bytes = await asyncio.wait_for(
                proc.communicate(),
                timeout=timeout_seconds,
            )

            duration_ms = (time.perf_counter() - t_start) * 1000.0
            stdout_text = stdout_bytes.decode("utf-8", errors="replace")[:65536]  # Max 64KB
            stderr_text = stderr_bytes.decode("utf-8", errors="replace")[:65536]

            return {
                "status": "success" if proc.returncode == 0 else "error",
                "command": command,
                "exit_code": proc.returncode,
                "stdout": stdout_text,
                "stderr": stderr_text,
                "duration_ms": duration_ms,
            }

        except asyncio.TimeoutError:
            if proc:
                try:
                    proc.kill()
                    await proc.wait()
                except Exception:
                    pass
            return {
                "status": "timeout",
                "command": command,
                "message": f"Command timed out after {timeout_seconds} seconds",
                "exit_code": -1,
            }
        except Exception as e:
            return {
                "status": "error",
                "command": command,
                "message": f"Execution failed: {e}",
            }
        finally:
            if self.emergency_stop and proc and hasattr(self.emergency_stop, "unregister_process"):
                self.emergency_stop.unregister_process(proc)
