"""
Astra Configuration Package.
"""

from astra.config.xdg import (
    get_cache_dir,
    get_config_dir,
    get_data_dir,
    get_runtime_dir,
    get_state_dir,
)
from astra.config.settings import (
    AstraSettings,
    DaemonSettings,
    DatabaseSettings,
    AISettings,
    SecuritySettings,
    ScreenSettings,
    VoiceSettings,
    PhoneSettings,
    get_settings,
    load_settings,
)
from astra.config.config import AstraConfig, get_config, reset_config, save_api_key

__all__ = [
    "get_cache_dir",
    "get_config_dir",
    "get_data_dir",
    "get_runtime_dir",
    "get_state_dir",
    "AstraSettings",
    "DaemonSettings",
    "DatabaseSettings",
    "AISettings",
    "SecuritySettings",
    "ScreenSettings",
    "VoiceSettings",
    "PhoneSettings",
    "get_settings",
    "load_settings",
    "AstraConfig",
    "get_config",
    "reset_config",
    "save_api_key",
]
