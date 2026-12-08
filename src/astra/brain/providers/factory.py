"""
Provider Factory for Astra 2.0 AI Brain.
"""

from typing import Optional

from astra.config.settings import AstraSettings, get_settings
from astra.brain.providers.base import BaseLLMProvider
from astra.brain.providers.ollama_provider import OllamaProvider
from astra.brain.providers.openai_provider import OpenAIProvider


def get_llm_provider(settings: Optional[AstraSettings] = None) -> BaseLLMProvider:
    """Instantiates the configured primary AI reasoning provider."""
    s = settings or get_settings()
    provider_name = s.ai.provider.lower()

    if provider_name == "ollama" or not s.ai.api_key:
        base_url = s.ai.base_url or "http://localhost:11434"
        return OllamaProvider(
            base_url=base_url,
            primary_model=s.ai.fallback_model or "qwen2.5:3b",
        )

    # Default: OpenAI-compatible
    base_url = s.ai.base_url or "https://api.openai.com/v1"
    primary_model = s.ai.primary_model
    fast_model = s.ai.fast_model

    if provider_name == "groq":
        if not s.ai.base_url:
            base_url = "https://api.groq.com/openai/v1"
        if primary_model == "gpt-4o" or not primary_model:
            primary_model = "qwen/qwen3.8-27b"
        if fast_model == "gpt-4o-mini" or not fast_model:
            fast_model = "openai/gpt-oss-20b"
    elif provider_name == "gemini" and not s.ai.base_url:
        base_url = "https://generativelanguage.googleapis.com/v1beta/openai"
    elif provider_name == "openrouter" and not s.ai.base_url:
        base_url = "https://openrouter.ai/api/v1"

    return OpenAIProvider(
        api_key=s.ai.api_key,
        base_url=base_url,
        primary_model=primary_model,
        fast_model=fast_model,
    )
