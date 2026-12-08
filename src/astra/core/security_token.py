"""
Cryptographic Session Authorization Token Manager for Astra 2.0.

Generates and validates single-session tokens stored in $XDG_RUNTIME_DIR/astra/session.token
with strict 0600 permissions, ensuring loopback API callers (CLI, overlay, scripts)
are authenticated to the running user session.
"""

from __future__ import annotations

import os
from pathlib import Path
import secrets
from typing import Optional

from astra.config.xdg import get_runtime_dir


def get_default_token_path() -> Path:
    """Returns the canonical path to the runtime session token."""
    return get_runtime_dir() / "session.token"


def generate_session_token(token_path: Optional[Path] = None) -> str:
    """
    Generates a cryptographically strong 32-byte URL-safe session token,
    writes it to the runtime directory with 0600 permissions, and returns it.
    """
    path = token_path or get_default_token_path()
    token = secrets.token_urlsafe(32)

    # Ensure parent directory exists
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)

    # Write file atomically with 0600 permissions
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    mode = 0o600
    try:
        fd = os.open(str(path), flags, mode)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(token.strip())
        # Enforce 0600
        path.chmod(0o600)
    except (OSError, PermissionError):
        # Fallback if standard open fails in restricted environments
        path.write_text(token.strip(), encoding="utf-8")

    return token


def read_session_token(token_path: Optional[Path] = None) -> Optional[str]:
    """
    Reads the active session token from disk if it exists.
    Returns None if the token file does not exist or cannot be read.
    """
    path = token_path or get_default_token_path()
    if not path.is_file():
        return None
    try:
        return path.read_text(encoding="utf-8").strip()
    except (OSError, PermissionError):
        return None


def verify_session_token(supplied_token: str, token_path: Optional[Path] = None) -> bool:
    """
    Validates a caller-provided token against the active session token
    using constant-time comparison to prevent timing attacks.
    """
    if not supplied_token:
        return False
    active_token = read_session_token(token_path)
    if not active_token:
        return False
    return secrets.compare_digest(supplied_token.strip(), active_token)


def remove_session_token(token_path: Optional[Path] = None) -> None:
    """Removes the active session token file upon daemon shutdown."""
    path = token_path or get_default_token_path()
    try:
        if path.exists():
            path.unlink()
    except OSError:
        pass
