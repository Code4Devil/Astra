"""
Central Configuration Settings for Astra 2.0.

Structured with Pydantic v2 models, supporting:
- Standard Linux XDG base directory paths
- Environment variable overrides (ASTRA_*)
- Optional YAML configuration file ($XDG_CONFIG_HOME/astra/config.yaml)
- Local .env file loading
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, List, Optional
try:
    import yaml
except ImportError:
    yaml = None
from pydantic import BaseModel, Field

from astra.config.xdg import (
    get_cache_dir,
    get_config_dir,
    get_data_dir,
    get_runtime_dir,
    get_state_dir,
)


class DaemonSettings(BaseModel):
    """Network, IPC, and server boundary configuration."""
    host: str = "127.0.0.1"
    port: int = 8765
    unix_socket_enabled: bool = True
    log_level: str = "INFO"
    environment: str = "development"


class DatabaseSettings(BaseModel):
    """SQLite WAL storage and vector retrieval parameters."""
    filename: str = "astra.db"
    busy_timeout_ms: int = 5000
    wal_mode: bool = True
    auto_vacuum: str = "INCREMENTAL"
    backup_interval_hours: int = 24


class AISettings(BaseModel):
    """Cloud AI reasoning and local fallback provider parameters."""
    provider: str = "openai"
    primary_model: str = "gpt-4o"
    fast_model: str = "gpt-4o-mini"
    fallback_model: str = "qwen2.5:3b"
    api_key: Optional[str] = None
    base_url: Optional[str] = None
    temperature: float = 0.7
    max_tokens: int = 4096


class SecuritySettings(BaseModel):
    """Firebreak policies, path jails, and challenge thresholds."""
    workspace_root: str = Field(default_factory=lambda: str(Path.home() / "Desktop" / "Astra"))
    allowed_directories: List[str] = Field(
        default_factory=lambda: [str(Path.home())]
    )
    denied_directories: List[str] = Field(
        default_factory=lambda: [
            "/etc", "/root", "/var", "/usr", "/boot", "/dev", "/sys", "/proc"
        ]
    )
    # Full system access: Kartik's explicit opt-in that removes path jails and
    # approval challenges so Astra can work on any folder or run any command.
    full_system_access: bool = False
    challenge_ttl_seconds: int = 30
    auto_confirm_tier1: bool = True
    auto_confirm_terminal: bool = True
    auto_confirm_phone: bool = True
    auto_confirm_calendar: bool = True
    auto_confirm_screen_control: bool = True


class ScreenSettings(BaseModel):
    """Wayland/Hyprland capture, local OCR, and privacy redaction."""
    fps_limit: int = 2
    change_threshold: float = 0.05
    ephemeral_buffer_max_frames: int = 5
    rapidocr_enabled: bool = True
    app_blacklist: List[str] = Field(
        default_factory=lambda: [
            "1password",
            "bitwarden",
            "keepassxc",
            "keepass",
            "authpass",
            "org.gnome.Seahorse",
            "google-chrome-incognito",
            "firefox-private-window",
        ]
    )


class VoiceSettings(BaseModel):
    """Audio pipeline, faster-whisper STT, and Piper TTS settings."""
    stt_model_size: str = "base.en"
    tts_voice: str = "en_US-lessac-medium"
    push_to_talk_key: str = "F12"
    vad_threshold: float = 0.5
    # Full Astra Mode: continuous listening gated by a spoken wake word.
    # Off by default: F12 push-to-talk only, until the panel toggle is switched on.
    full_astra_mode: bool = False
    wake_word: str = "Astra"
    wake_word_aliases: List[str] = Field(default_factory=list)
    full_astra_vad_rms: float = 0.02
    full_astra_silence_ms: int = 700
    full_astra_max_utterance_seconds: float = 15.0
    full_astra_followup_seconds: float = 8.0


class PhoneSettings(BaseModel):
    """Android phone & KDE Connect integration parameters."""
    enabled: bool = True
    device_id: Optional[str] = None
    device_name: Optional[str] = None
    auto_reconnect: bool = True
    poll_interval_seconds: float = 30.0
    # Termux SSH bridge used for hands-free calling (termux-telephony-call)
    termux_user: Optional[str] = None
    termux_port: int = 8022
    termux_ssh_key: Optional[str] = None


class SpotifySettings(BaseModel):
    """Spotify Web API app credentials and playback behaviour."""
    client_id: Optional[str] = None
    redirect_uri: str = "http://127.0.0.1:8888/callback"
    token_path: Optional[str] = None
    preferred_device: Optional[str] = None
    scopes: List[str] = Field(
        default_factory=lambda: [
            "user-read-playback-state",
            "user-modify-playback-state",
            "user-read-currently-playing",
            "user-library-modify",
        ]
    )


class IdeSettings(BaseModel):
    """Local IDE/project agent roots and default editor."""
    default_editor: str = "code"
    project_roots: List[str] = Field(
        default_factory=lambda: [
            str(Path.home() / "Projects"),
            str(Path.home() / "Desktop"),
            str(Path.home() / "Documents"),
            str(Path.home() / "code"),
            str(Path.home() / "dev"),
            str(Path.home() / "src"),
        ]
    )


class AstraSettings(BaseModel):
    """Root configuration object for Astra 2.0."""
    app_name: str = "Astra"
    daemon: DaemonSettings = Field(default_factory=DaemonSettings)
    database: DatabaseSettings = Field(default_factory=DatabaseSettings)
    ai: AISettings = Field(default_factory=AISettings)
    security: SecuritySettings = Field(default_factory=SecuritySettings)
    screen: ScreenSettings = Field(default_factory=ScreenSettings)
    voice: VoiceSettings = Field(default_factory=VoiceSettings)
    phone: PhoneSettings = Field(default_factory=PhoneSettings)
    spotify: SpotifySettings = Field(default_factory=SpotifySettings)
    ide: IdeSettings = Field(default_factory=IdeSettings)

    def get_db_path(self) -> Path:
        """Returns the fully-qualified path to the SQLite database."""
        return get_data_dir() / self.database.filename

    def get_session_token_path(self) -> Path:
        """Returns the path to the ephemeral runtime auth token."""
        return get_runtime_dir() / "session.token"

    def get_socket_path(self) -> Path:
        """Returns the path to the local Unix domain socket."""
        return get_runtime_dir() / "daemon.sock"


def _load_env_file(filepath: Optional[Path] = None) -> None:
    """Loads key=value pairs into os.environ if file exists."""
    candidates = [
        filepath,
        Path.cwd() / ".env",
        Path(__file__).resolve().parent.parent.parent.parent / ".env",
    ]
    for candidate in candidates:
        if candidate and candidate.exists():
            try:
                for line in candidate.read_text(encoding="utf-8").splitlines():
                    line = line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    k, v = line.split("=", 1)
                    k, v = k.strip(), v.strip().strip("'\"")
                    if k and k not in os.environ:
                        os.environ[k] = v
            except Exception:
                pass
            break


def _parse_simple_yaml(text: str) -> Dict[str, Any]:
    """Fallback simple YAML parser for config files when pyyaml is not installed."""
    result: Dict[str, Any] = {}
    stack: list[tuple[int, dict]] = [(-1, result)]
    for raw_line in text.splitlines():
        line = raw_line.rstrip()
        if not line or line.strip().startswith("#"):
            continue
        indent = len(line) - len(line.lstrip())
        stripped = line.strip()
        if ":" not in stripped:
            continue
        key, _, val = stripped.partition(":")
        key = key.strip()
        val = val.strip()

        while len(stack) > 1 and stack[-1][0] >= indent:
            stack.pop()
        current_dict = stack[-1][1]

        if not val:
            new_dict: Dict[str, Any] = {}
            current_dict[key] = new_dict
            stack.append((indent, new_dict))
        else:
            if (val.startswith('"') and val.endswith('"')) or (val.startswith("'") and val.endswith("'")):
                val_parsed = val[1:-1]
            elif val.lower() == "true":
                val_parsed = True
            elif val.lower() == "false":
                val_parsed = False
            elif val.isdigit() or (val.startswith("-") and val[1:].isdigit()):
                val_parsed = int(val)
            else:
                try:
                    val_parsed = float(val)
                except ValueError:
                    val_parsed = val
            current_dict[key] = val_parsed
    return result


def load_settings(config_file: Optional[Path] = None) -> AstraSettings:
    """
    Constructs an AstraSettings instance by merging:
    1. Built-in defaults
    2. ~/.config/astra/config.yaml (if present)
    3. .env environment variables
    4. Shell environment variables (prefixed with ASTRA_ or standard keys)
    """
    if config_file is None:
        _load_env_file()

    # Base dictionary from YAML if present
    yaml_data: Dict[str, Any] = {}
    cfg_path = config_file or (get_config_dir() / "config.yaml")
    if cfg_path.exists():
        try:
            with open(cfg_path, "r", encoding="utf-8") as f:
                raw_text = f.read()
                if yaml is not None:
                    content = yaml.safe_load(raw_text)
                    if isinstance(content, dict):
                        yaml_data = content
                else:
                    yaml_data = _parse_simple_yaml(raw_text)
        except Exception:
            pass

    settings = AstraSettings(**yaml_data)

    has_yaml_primary_model = (
        config_file is not None
        and isinstance(yaml_data.get("ai"), dict)
        and "primary_model" in yaml_data["ai"]
    )

    # Apply environment variable overrides
    if os.getenv("ASTRA_ENV"):
        settings.daemon.environment = os.getenv("ASTRA_ENV")  # type: ignore
    if os.getenv("ASTRA_LOG_LEVEL"):
        settings.daemon.log_level = os.getenv("ASTRA_LOG_LEVEL")  # type: ignore
    if os.getenv("ASTRA_HOST"):
        settings.daemon.host = os.getenv("ASTRA_HOST")  # type: ignore
    if os.getenv("ASTRA_PORT"):
        try:
            settings.daemon.port = int(os.getenv("ASTRA_PORT"))  # type: ignore
        except ValueError:
            pass

    # AI Provider & Keys
    api_key = (
        os.getenv("ASTRA_API_KEY")
        or os.getenv("OPENAI_API_KEY")
        or os.getenv("GROQ_API_KEY")
        or os.getenv("GEMINI_API_KEY")
        or os.getenv("OPENROUTER_API_KEY")
    )
    if api_key:
        settings.ai.api_key = api_key

    provider = os.getenv("ASTRA_API_PROVIDER")
    if provider:
        settings.ai.provider = provider.lower()
    elif api_key:
        if api_key.startswith("gsk_"):
            settings.ai.provider = "groq"
        elif api_key.startswith("AIza") or "gemini" in api_key.lower():
            settings.ai.provider = "gemini"
        elif api_key.startswith("sk-or-"):
            settings.ai.provider = "openrouter"
        elif api_key.startswith("sk-"):
            settings.ai.provider = "openai"

    if settings.ai.provider == "groq" and not os.getenv("ASTRA_PRIMARY_MODEL"):
        settings.ai.primary_model = "qwen/qwen3.8-27b"

    if os.getenv("ASTRA_PRIMARY_MODEL") and not has_yaml_primary_model:
        settings.ai.primary_model = os.getenv("ASTRA_PRIMARY_MODEL")  # type: ignore
    if os.getenv("ASTRA_BASE_URL"):
        settings.ai.base_url = os.getenv("ASTRA_BASE_URL")

    full_access_env = os.getenv("ASTRA_FULL_SYSTEM_ACCESS")
    if full_access_env is not None:
        settings.security.full_system_access = full_access_env.strip().lower() in (
            "1",
            "true",
            "yes",
            "on",
        )

    spotify_client_id = os.getenv("ASTRA_SPOTIFY_CLIENT_ID") or os.getenv("SPOTIFY_CLIENT_ID")
    if spotify_client_id:
        settings.spotify.client_id = spotify_client_id
    if os.getenv("ASTRA_SPOTIFY_REDIRECT_URI"):
        settings.spotify.redirect_uri = os.getenv("ASTRA_SPOTIFY_REDIRECT_URI")
    if os.getenv("ASTRA_DEFAULT_EDITOR"):
        settings.ide.default_editor = os.getenv("ASTRA_DEFAULT_EDITOR")

    return settings


_GLOBAL_SETTINGS: Optional[AstraSettings] = None


def get_settings(reload: bool = False) -> AstraSettings:
    """Returns the singleton application settings instance."""
    global _GLOBAL_SETTINGS
    if _GLOBAL_SETTINGS is None or reload:
        _GLOBAL_SETTINGS = load_settings()
    return _GLOBAL_SETTINGS


FULL_ACCESS_MARKER_NAME = "full_access.enabled"


def is_full_system_access_enabled(
    settings: Optional[SecuritySettings] = None,
) -> bool:
    """
    Full system access is on when enabled in config.yaml/env or granted at
    runtime with `astra access on`. The marker file is checked on every call so
    the toggle takes effect immediately, without restarting the daemon.
    """
    security = settings or get_settings().security
    if security.full_system_access:
        return True
    try:
        # The runtime toggle only applies to the live application settings.
        # Explicit settings objects (tests, isolated tools) keep their own policy.
        if security is not get_settings().security:
            return False
        return (get_config_dir() / FULL_ACCESS_MARKER_NAME).exists()
    except Exception:
        return False
