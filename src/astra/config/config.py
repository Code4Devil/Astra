"""
Centralized Configuration for Astra Runtime.
Supports automatic .env loading, cloud LLM providers (Groq, OpenAI, Gemini, OpenRouter),
and local Ollama inference fallback.
"""

from dataclasses import dataclass, field
import os
from pathlib import Path
from typing import Optional


ENV_FILE = Path("/home/kartikgrover/Desktop/Astra/.env")


def load_env_file(filepath: Path = ENV_FILE) -> None:
    """Reads key=value pairs from .env and injects them into os.environ if not already set."""
    if not filepath.exists():
        return
    try:
        content = filepath.read_text(encoding="utf-8")
        for line in content.splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k, v = k.strip(), v.strip().strip("'\"")
            if k:
                os.environ[k] = v
    except Exception:
        pass


# Auto-load .env on module import
load_env_file()


def detect_provider(api_key: Optional[str]) -> str:
    """Auto-detects provider based on environment variables or API key prefix."""
    if os.getenv("ASTRA_API_PROVIDER"):
        return os.getenv("ASTRA_API_PROVIDER").lower()
    if os.getenv("GROQ_API_KEY") or (api_key and api_key.startswith("gsk_")):
        return "groq"
    if os.getenv("GEMINI_API_KEY") or (api_key and (api_key.startswith("AIza") or "gemini" in api_key.lower())):
        return "gemini"
    if os.getenv("OPENROUTER_API_KEY") or (api_key and api_key.startswith("sk-or-")):
        return "openrouter"
    if os.getenv("OPENAI_API_KEY") or (api_key and (api_key.startswith("sk-proj-") or api_key.startswith("sk-"))):
        return "openai"
    return "ollama"


def default_base_url_for_provider(provider: str) -> str:
    if provider == "groq":
        return "https://api.groq.com/openai/v1"
    if provider == "openai":
        return "https://api.openai.com/v1"
    if provider == "gemini":
        return "https://generativelanguage.googleapis.com/v1beta/openai"
    if provider == "openrouter":
        return "https://openrouter.ai/api/v1"
    return "http://localhost:11434"


def default_model_for_provider(provider: str) -> str:
    if provider == "groq":
        return "llama-3.3-70b-versatile"
    if provider == "openai":
        return "gpt-4o-mini"
    if provider == "gemini":
        return "gemini-2.0-flash"
    if provider == "openrouter":
        return "meta-llama/llama-3.3-70b-instruct"
    return "qwen2.5:3b"


@dataclass
class AstraConfig:
    """Central configuration parameters for Astra."""

    app_name: str = "Astra"
    environment: str = field(default_factory=lambda: os.getenv("ASTRA_ENV", "development"))
    log_level: str = field(default_factory=lambda: os.getenv("ASTRA_LOG_LEVEL", "INFO"))
    data_dir: Path = field(
        default_factory=lambda: Path(
            os.getenv("ASTRA_DATA_DIR", str(Path.home() / ".astra"))
        )
    )
    db_path: Path = field(init=False)
    default_model: str = field(
        default_factory=lambda: os.getenv("ASTRA_DEFAULT_MODEL", "astra-deterministic-v1")
    )
    auto_confirm_level1: bool = True

    # Cloud LLM API Key Configuration
    api_key: Optional[str] = field(
        default_factory=lambda: (
            os.getenv("ASTRA_API_KEY") or
            os.getenv("GROQ_API_KEY") or
            os.getenv("OPENAI_API_KEY") or
            os.getenv("GEMINI_API_KEY") or
            os.getenv("OPENROUTER_API_KEY")
        )
    )
    api_provider: str = field(init=False)
    api_base_url: str = field(init=False)
    api_model: str = field(init=False)

    # Local LLM (Ollama) Fallback Configuration
    ollama_base_url: str = field(default_factory=lambda: os.getenv("ASTRA_OLLAMA_URL", "http://localhost:11434"))
    ollama_model: str = field(default_factory=lambda: os.getenv("ASTRA_OLLAMA_MODEL", "qwen2.5:3b"))

    # Web UI Configuration
    ui_host: str = field(default_factory=lambda: os.getenv("ASTRA_UI_HOST", "127.0.0.1"))
    ui_port: int = field(default_factory=lambda: int(os.getenv("ASTRA_UI_PORT", "8765")))

    def __post_init__(self) -> None:
        try:
            self.data_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            fallback = Path("/tmp/.astra")
            fallback.mkdir(parents=True, exist_ok=True)
            self.data_dir = fallback
        self.db_path = self.data_dir / "astra_memory.db"

        # Resolve provider, URL, and model
        self.api_provider = detect_provider(self.api_key)
        self.api_base_url = (
            os.getenv("ASTRA_API_BASE_URL") or default_base_url_for_provider(self.api_provider)
        )
        self.api_model = (
            os.getenv("ASTRA_API_MODEL") or default_model_for_provider(self.api_provider)
        )


_config_instance: Optional[AstraConfig] = None


def get_config() -> AstraConfig:
    """Returns singleton configuration instance."""
    global _config_instance
    if _config_instance is None:
        _config_instance = AstraConfig()
    return _config_instance


def reset_config() -> AstraConfig:
    """Resets configuration instance."""
    global _config_instance
    load_env_file()
    _config_instance = AstraConfig()
    return _config_instance


def save_api_key(
    api_key: str,
    provider: Optional[str] = None,
    model: Optional[str] = None
) -> AstraConfig:
    """Saves API key to .env file and updates the active runtime configuration."""
    api_key = api_key.strip()

    if not api_key:
        # Clear cloud keys and revert to local Ollama
        for k in ["ASTRA_API_KEY", "ASTRA_API_PROVIDER", "ASTRA_API_BASE_URL", "ASTRA_API_MODEL", "GROQ_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY"]:
            os.environ.pop(k, None)
        ENV_FILE.write_text("# Astra Environment Configuration\nOLLAMA_IGPU_ENABLE=1\n", encoding="utf-8")
        return reset_config()

    detected_prov = provider or detect_provider(api_key)
    chosen_model = model or default_model_for_provider(detected_prov)
    chosen_url = default_base_url_for_provider(detected_prov)

    # Write to .env
    lines = [
        "# Astra Environment Configuration",
        f"ASTRA_API_KEY={api_key}",
        f"ASTRA_API_PROVIDER={detected_prov}",
        f"ASTRA_API_BASE_URL={chosen_url}",
        f"ASTRA_API_MODEL={chosen_model}",
        "OLLAMA_IGPU_ENABLE=1\n"
    ]
    ENV_FILE.write_text("\n".join(lines), encoding="utf-8")

    # Update current process environment
    os.environ["ASTRA_API_KEY"] = api_key
    os.environ["ASTRA_API_PROVIDER"] = detected_prov
    os.environ["ASTRA_API_BASE_URL"] = chosen_url
    os.environ["ASTRA_API_MODEL"] = chosen_model

    return reset_config()
