"""
Termux Bridge Client for Astra 2.0 Phone Integration.

Enables 100% hands-free automatic SIM dialing, telephony inspection,
and companion actions via Termux:API over secure local SSH (port 8022).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path
import shutil
import subprocess
from typing import Any, Dict, List, Optional

logger = logging.getLogger("astra.integrations.phone.termux")

DEFAULT_SSH_KEY = Path.home() / ".local" / "share" / "astra" / "ssh" / "astra_phone_key"


class TermuxClient:
    """
    Client managing SSH-based telephony automation through Termux:API.
    """

    def __init__(
        self,
        ssh_key_path: Optional[Path] = None,
        port: Optional[int] = None,
        user: Optional[str] = None,
    ) -> None:
        settings_user: Optional[str] = None
        settings_port: Optional[int] = None
        settings_key: Optional[str] = None
        try:
            from astra.config.settings import get_settings

            phone_settings = get_settings().phone
            settings_user = getattr(phone_settings, "termux_user", None)
            settings_port = getattr(phone_settings, "termux_port", None)
            settings_key = getattr(phone_settings, "termux_ssh_key", None)
        except Exception:
            pass

        self.ssh_key_path = (
            ssh_key_path
            or (Path(settings_key).expanduser() if settings_key else DEFAULT_SSH_KEY)
        )
        self.port = int(port or settings_port or 8022)
        # Termux sshd runs as the app user (u0_aNNN); SSH must send it explicitly.
        self.user = (user or os.getenv("ASTRA_TERMUX_USER") or settings_user or "").strip()
        self._cached_ip: Optional[str] = None
        self._is_available: bool = False
        self.last_error: str = ""

    def is_key_configured(self) -> bool:
        """Checks if the Astra phone bridge SSH key exists."""
        return self.ssh_key_path.exists()

    def get_public_key_text(self) -> Optional[str]:
        """Returns the public key contents to authorize in Termux."""
        pub_path = self.ssh_key_path.with_suffix(".pub")
        if pub_path.exists():
            try:
                return pub_path.read_text(encoding="utf-8").strip()
            except Exception:
                pass
        return None

    def _ssh_command(self, target_ip: str, remote_cmd: str) -> List[str]:
        """Builds the SSH argv addressed to the phone's Termux sshd."""
        cmd = ["ssh", "-i", str(self.ssh_key_path), "-p", str(self.port)]
        if self.user:
            cmd.extend(["-l", self.user])
        cmd.extend(
            [
                "-o", "StrictHostKeyChecking=no",
                "-o", "UserKnownHostsFile=/dev/null",
                "-o", "ConnectTimeout=4",
                "-o", "BatchMode=yes",
            ]
        )
        cmd.extend([target_ip, remote_cmd])
        return cmd

    @staticmethod
    def _tcp_open(host: str, port: int, timeout: float = 1.5) -> bool:
        """Returns True when something is listening on host:port."""
        import socket

        try:
            with socket.create_connection((host, int(port)), timeout=timeout):
                return True
        except OSError:
            return False

    async def probe_connection(self, target_ip: str) -> bool:
        """
        Tests whether Termux SSH is listening on target_ip:port and accepts our key.
        Records the precise failure in ``last_error`` so callers can explain it.
        """
        self.last_error = ""
        if not self.is_key_configured():
            self.last_error = f"Astra phone SSH key is missing at {self.ssh_key_path}."
            self._is_available = False
            return False
        if not target_ip:
            self.last_error = "No phone IP address is known."
            self._is_available = False
            return False

        loop = asyncio.get_running_loop()
        try:
            port_open = await loop.run_in_executor(
                None, lambda: self._tcp_open(target_ip, self.port)
            )
        except Exception:
            port_open = False

        if not port_open:
            self.last_error = (
                f"Termux sshd is not listening on {target_ip}:{self.port}. In Termux run "
                "'pkg install openssh termux-api', then 'sshd' and 'termux-wake-lock'."
            )
            self._is_available = False
            return False

        if not self.user:
            self.last_error = (
                "Termux SSH username is unknown. Run 'whoami' in Termux and set "
                "phone.termux_user in ~/.config/astra/config.yaml (e.g. u0_a123)."
            )
            self._is_available = False
            return False

        try:
            res = await loop.run_in_executor(
                None,
                lambda: subprocess.run(
                    self._ssh_command(target_ip, "echo astra_ok"),
                    capture_output=True,
                    text=True,
                    timeout=6.0,
                    check=False,
                ),
            )
            if res.returncode == 0 and "astra_ok" in res.stdout:
                self._is_available = True
                self._cached_ip = target_ip
                return True

            stderr = (res.stderr or "").strip()
            if "Permission denied" in stderr:
                self.last_error = (
                    f"Termux rejected the Astra key for user '{self.user}'. Append "
                    f"{self.ssh_key_path}.pub to ~/.ssh/authorized_keys in Termux."
                )
            else:
                self.last_error = f"Termux SSH failed: {stderr or f'exit code {res.returncode}'}"
            self._is_available = False
            return False
        except Exception as e:
            self.last_error = f"Termux SSH probe failed: {e}"
            self._is_available = False
            return False

    async def execute_termux_command(self, target_ip: str, remote_cmd: str) -> Dict[str, Any]:
        """
        Executes a command inside Termux on the phone via SSH.
        """
        if not self.is_key_configured():
            return {"status": "error", "message": "Astra Termux SSH key is not generated."}

        loop = asyncio.get_running_loop()
        try:
            cmd = self._ssh_command(target_ip, remote_cmd)
            res = await loop.run_in_executor(
                None,
                lambda: subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    timeout=10.0,
                    check=False,
                ),
            )
            if res.returncode == 0:
                return {
                    "status": "success",
                    "stdout": res.stdout.strip(),
                    "stderr": res.stderr.strip(),
                }
            return {
                "status": "error",
                "returncode": res.returncode,
                "stderr": res.stderr.strip(),
                "stdout": res.stdout.strip(),
            }
        except Exception as e:
            return {"status": "error", "message": str(e)}

    async def initiate_call(self, target_ip: str, phone_number: str) -> Dict[str, Any]:
        """
        Directly initiates an automated phone call via termux-telephony-call.
        Bypasses dialer screen confirmation for 100% hands-free calling.
        """
        clean_number = "".join(ch for ch in phone_number if ch.isdigit() or ch == "+")
        if not clean_number or len(clean_number) < 3:
            return {"status": "error", "message": f"Invalid phone number '{phone_number}'."}

        logger.info("Executing automated Termux call to %s via %s:%d...", clean_number, target_ip, self.port)
        res = await self.execute_termux_command(
            target_ip,
            f"termux-telephony-call '{clean_number}'",
        )
        if res.get("status") == "success":
            return {
                "status": "success",
                "method": "termux_automated",
                "placed_call": True,
                "phone_number": clean_number,
                "message": f"Automatically placed phone call to {clean_number} through Android SIM card.",
            }
        self.last_error = (
            self.last_error
            or str(res.get("stderr") or res.get("message") or "termux-telephony-call failed")
        )
        return {
            "status": "error",
            "method": "termux_automated",
            "placed_call": False,
            "hint": self.last_error,
            "message": f"Termux call failed: {res.get('stderr') or res.get('message')}",
        }

    async def get_telephony_device_info(self, target_ip: str) -> Dict[str, Any]:
        """
        Queries Android cellular device & network status via termux-telephony-deviceinfo.
        """
        res = await self.execute_termux_command(target_ip, "termux-telephony-deviceinfo")
        if res.get("status") == "success" and res.get("stdout"):
            try:
                data = json.loads(res["stdout"])
                return {"status": "success", "info": data}
            except Exception:
                return {"status": "success", "raw": res["stdout"]}
        return {"status": "error", "message": res.get("stderr") or "No info returned"}
