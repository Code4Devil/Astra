"""
XDG Base Directory Specification helper for Astra 2.0.

Provides standard Linux paths for user configuration, persistent data,
state/logs, temporary runtime files (sockets, session tokens), and caches.
Gracefully handles read-only sandboxes and test environments.
"""

import os
from pathlib import Path


def _safe_mkdir(path: Path, mode: int = 0o777) -> Path:
    """Attempts to create directory, falling back to /tmp if read-only."""
    try:
        path.mkdir(mode=mode, parents=True, exist_ok=True)
        return path
    except (OSError, PermissionError):
        pass
    fallback = Path("/tmp") / path.name
    try:
        fallback.mkdir(mode=mode, parents=True, exist_ok=True)
        return fallback
    except Exception:
        return path


def get_config_dir() -> Path:
    """
    Returns $XDG_CONFIG_HOME/astra (defaults to ~/.config/astra).
    Used for user-editable YAML configuration, custom prompts, and overrides.
    """
    base = os.getenv("XDG_CONFIG_HOME")
    path = Path(base) / "astra" if base else Path.home() / ".config" / "astra"
    return _safe_mkdir(path)


def get_data_dir() -> Path:
    """
    Returns $XDG_DATA_HOME/astra (defaults to ~/.local/share/astra).
    Used for primary SQLite databases, vector embeddings, and persistent models.
    """
    # Allow overriding via ASTRA_DATA_DIR for backwards compatibility / tests
    override = os.getenv("ASTRA_DATA_DIR")
    if override:
        return _safe_mkdir(Path(override))

    base = os.getenv("XDG_DATA_HOME")
    path = Path(base) / "astra" if base else Path.home() / ".local" / "share" / "astra"
    return _safe_mkdir(path)


def get_state_dir() -> Path:
    """
    Returns $XDG_STATE_HOME/astra (defaults to ~/.local/state/astra).
    Used for persistent execution logs, audit trails, and crash recovery checkpoints.
    """
    base = os.getenv("XDG_STATE_HOME")
    path = Path(base) / "astra" if base else Path.home() / ".local" / "state" / "astra"
    return _safe_mkdir(path)


def get_cache_dir() -> Path:
    """
    Returns $XDG_CACHE_HOME/astra (defaults to ~/.cache/astra).
    Used for Piper voice models, Whisper weights, and OCR checkpoints.
    """
    base = os.getenv("XDG_CACHE_HOME")
    path = Path(base) / "astra" if base else Path.home() / ".cache" / "astra"
    return _safe_mkdir(path)


def get_runtime_dir() -> Path:
    """
    Returns $XDG_RUNTIME_DIR/astra (e.g. /run/user/<uid>/astra or /tmp/astra-<uid>).
    Used for Unix domain sockets, session authorization tokens, and ephemeral RAM locks.
    Created with restrictive permissions (0700).
    """
    base = os.getenv("XDG_RUNTIME_DIR")
    uid = os.getuid() if hasattr(os, "getuid") else 1000
    if base and Path(base).is_dir():
        path = Path(base) / "astra"
    else:
        path = Path(f"/tmp/astra-{uid}")

    try:
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
        path.chmod(0o700)
    except (OSError, PermissionError):
        pass
    return path
