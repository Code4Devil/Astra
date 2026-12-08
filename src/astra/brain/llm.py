"""
Unified LLM Provider module for Astra Brain.
Supports Cloud LLM APIs (Groq, OpenAI, Google Gemini, OpenRouter) with ultra-low latency,
and falls back to local Ollama with AMD Radeon Vulkan GPU acceleration.
"""

import asyncio
import json
from pathlib import Path
from typing import Any, AsyncGenerator, Callable, Dict, List, Optional
import urllib.error
import urllib.request
import uuid

from astra.config.config import get_config
from astra.utils.logging import setup_logger

logger = setup_logger("astra.brain.llm")

# Cloud providers that expose an OpenAI-compatible Whisper transcription endpoint.
TRANSCRIPTION_MODELS: Dict[str, str] = {
    "groq": "whisper-large-v3-turbo",
    "openai": "whisper-1",
}


class LLMUnavailableError(Exception):
    """Raised when the LLM provider cannot be reached."""
    pass


def _sniff_audio_format(audio_data: bytes) -> tuple[str, str]:
    """Best-effort detection of container type for a raw audio payload."""
    if audio_data.startswith(b"OggS"):
        return "audio.ogg", "audio/ogg"
    if audio_data.startswith(b"RIFF"):
        return "audio.wav", "audio/wav"
    if audio_data.startswith(b"ID3") or audio_data.startswith(b"\xff\xfb"):
        return "audio.mp3", "audio/mpeg"
    if audio_data.startswith(b"\x1aE\xdf\xa3"):
        return "audio.webm", "audio/webm"
    # Browsers commonly record WebM/Opus via MediaRecorder.
    return "audio.webm", "audio/webm"


def _encode_multipart(
    fields: Dict[str, str],
    file_field: str,
    filename: str,
    file_bytes: bytes,
    content_type: str
) -> tuple[bytes, str]:
    """Builds a multipart/form-data body without external dependencies."""
    boundary = f"----AstraBoundary{uuid.uuid4().hex}"
    parts: List[bytes] = []
    for name, value in fields.items():
        parts.append(
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="{name}"\r\n\r\n'
                f"{value}\r\n"
            ).encode("utf-8")
        )
    parts.append(
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{file_field}"; filename="{filename}"\r\n'
            f"Content-Type: {content_type}\r\n\r\n"
        ).encode("utf-8")
    )
    parts.append(file_bytes)
    parts.append(f"\r\n--{boundary}--\r\n".encode("utf-8"))
    return b"".join(parts), boundary


class UnifiedLLMClient:
    """
    Unified client for interacting with Cloud LLMs (OpenAI-compatible) and Local LLMs (Ollama).
    Supports token streaming, keep_alive caching, and dynamic provider switching.
    """

    def __init__(
        self,
        base_url: Optional[str] = None,
        default_model: Optional[str] = None,
        api_key: Optional[str] = None,
        timeout: float = 60.0
    ) -> None:
        self.reload_config(base_url, default_model, api_key, timeout)

    def reload_config(
        self,
        base_url: Optional[str] = None,
        default_model: Optional[str] = None,
        api_key: Optional[str] = None,
        timeout: float = 60.0
    ) -> None:
        """Refreshes active provider, keys, and base URLs from current AstraConfig."""
        config = get_config()
        self.api_key = api_key or config.api_key
        self.timeout = timeout

        is_explicit_local = False
        if base_url:
            from urllib.parse import urlparse
            try:
                parsed = urlparse(base_url)
                if parsed.hostname in ("127.0.0.1", "localhost", "0.0.0.0", "::1"):
                    is_explicit_local = True
            except Exception:
                pass

        if self.api_key and not is_explicit_local:
            self.is_cloud = True
            self.provider = config.api_provider
            self.base_url = (base_url or config.api_base_url).rstrip("/")
            self.default_model = default_model or config.api_model
        else:
            self.is_cloud = False
            self.provider = "ollama"
            self.base_url = (base_url or config.ollama_base_url).rstrip("/")
            self.default_model = default_model or config.ollama_model

        # Whisper transcription is only offered by OpenAI-compatible cloud providers.
        self.transcription_model: Optional[str] = TRANSCRIPTION_MODELS.get(self.provider) if self.is_cloud else None
        self.transcription_url: Optional[str] = f"{self.base_url}/audio/transcriptions" if self.transcription_model else None
        self.supports_transcription: bool = bool(self.transcription_url and self.api_key)

    def is_available(self) -> bool:
        """Checks if the LLM provider is configured and reachable."""
        if self.is_cloud:
            return bool(self.api_key)

        url = f"{self.base_url}/api/version"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Astra-Client"})
            with urllib.request.urlopen(req, timeout=1.5) as resp:
                return resp.status == 200
        except Exception:
            return False

    async def is_available_async(self) -> bool:
        """Asynchronously checks if the LLM service is accessible."""
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, self.is_available)

    def list_models(self) -> List[str]:
        """Lists available models (from local Ollama or cloud default)."""
        if self.is_cloud:
            return [self.default_model]

        url = f"{self.base_url}/api/tags"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Astra-Client"})
            with urllib.request.urlopen(req, timeout=3.0) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                return [m.get("name") for m in data.get("models", [])]
        except Exception as e:
            logger.debug(f"Could not retrieve local models list: {e}")
            return []

    def has_model(self, model_name: Optional[str] = None) -> bool:
        """Checks if requested model is ready."""
        if self.is_cloud:
            return True
        target = (model_name or self.default_model).lower()
        models = [m.lower() for m in self.list_models()]
        return any(target in m or m.startswith(target) for m in models)

    def is_model_ready(self, model_name: Optional[str] = None) -> bool:
        """Checks if provider is ready to generate immediately."""
        if self.is_cloud:
            return bool(self.api_key)
        return self.is_available() and self.has_model(model_name)

    async def is_model_ready_async(self, model_name: Optional[str] = None) -> bool:
        """Asynchronously checks if provider is ready to generate immediately."""
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, lambda: self.is_model_ready(model_name))

    async def list_models_async(self) -> List[str]:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, self.list_models)

    def pull_model(
        self,
        model_name: str,
        progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None
    ) -> bool:
        """Pulls a model in local Ollama."""
        if self.is_cloud:
            return True

        url = f"{self.base_url}/api/pull"
        payload = json.dumps({"name": model_name, "stream": True}).encode("utf-8")
        try:
            req = urllib.request.Request(
                url,
                data=payload,
                headers={"Content-Type": "application/json", "User-Agent": "Astra-Client"},
                method="POST"
            )
            with urllib.request.urlopen(req, timeout=600.0) as resp:
                for line in resp:
                    if not line:
                        continue
                    try:
                        chunk = json.loads(line.decode("utf-8"))
                        if progress_callback:
                            progress_callback(chunk)
                    except json.JSONDecodeError:
                        continue
            return True
        except Exception as e:
            logger.error(f"Failed to pull model '{model_name}': {e}")
            return False

    async def chat_async(
        self,
        messages: List[Dict[str, str]],
        model: Optional[str] = None,
        temperature: float = 0.3
    ) -> str:
        """Non-streaming chat generation."""
        target_model = model or self.default_model
        loop = asyncio.get_running_loop()

        if self.is_cloud:
            url = f"{self.base_url}/chat/completions"
            headers = {
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
                "User-Agent": "Astra-Client"
            }
            payload = json.dumps({
                "model": target_model,
                "messages": messages,
                "temperature": temperature,
                "stream": False
            }).encode("utf-8")

            def _do_cloud() -> str:
                req = urllib.request.Request(url, data=payload, headers=headers, method="POST")
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                    return data["choices"][0]["message"]["content"]

            try:
                return await loop.run_in_executor(None, _do_cloud)
            except Exception as e:
                logger.warning(f"Cloud LLM request failed: {e}")
                raise LLMUnavailableError(f"Cloud LLM error: {e}") from e

        # Local Ollama
        url = f"{self.base_url}/api/chat"
        payload = json.dumps({
            "model": target_model,
            "messages": messages,
            "stream": False,
            "options": {"temperature": temperature},
            "keep_alive": -1
        }).encode("utf-8")

        def _do_ollama() -> str:
            req = urllib.request.Request(
                url,
                data=payload,
                headers={"Content-Type": "application/json", "User-Agent": "Astra-Client"},
                method="POST"
            )
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                return data.get("message", {}).get("content", "")

        try:
            return await loop.run_in_executor(None, _do_ollama)
        except Exception as e:
            logger.warning(f"Local LLM chat failed: {e}")
            raise LLMUnavailableError(f"Local LLM error: {e}") from e

    async def stream_chat_async(
        self,
        messages: List[Dict[str, str]],
        model: Optional[str] = None,
        temperature: float = 0.3
    ) -> AsyncGenerator[str, None]:
        """Streaming token-by-token generation."""
        target_model = model or self.default_model
        queue: asyncio.Queue[Optional[str]] = asyncio.Queue()
        loop = asyncio.get_running_loop()
        worker_error: List[Exception] = []

        if self.is_cloud:
            url = f"{self.base_url}/chat/completions"
            headers = {
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
                "User-Agent": "Astra-Client"
            }
            payload = json.dumps({
                "model": target_model,
                "messages": messages,
                "temperature": temperature,
                "stream": True
            }).encode("utf-8")

            def _cloud_stream_worker() -> None:
                try:
                    req = urllib.request.Request(url, data=payload, headers=headers, method="POST")
                    with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                        for line in resp:
                            if not line:
                                continue
                            line_str = line.decode("utf-8", errors="replace").strip()
                            if not line_str.startswith("data:"):
                                continue
                            data_str = line_str[5:].strip()
                            if data_str == "[DONE]":
                                break
                            try:
                                chunk = json.loads(data_str)
                                choices = chunk.get("choices", [])
                                if choices:
                                    delta = choices[0].get("delta", {})
                                    token = delta.get("content", "")
                                    if token:
                                        loop.call_soon_threadsafe(queue.put_nowait, token)
                            except json.JSONDecodeError:
                                continue
                except Exception as ex:
                    logger.debug(f"Cloud LLM streaming error: {ex}")
                    worker_error.append(ex)
                finally:
                    loop.call_soon_threadsafe(queue.put_nowait, None)

            worker_task = loop.run_in_executor(None, _cloud_stream_worker)
        else:
            url = f"{self.base_url}/api/chat"
            payload = json.dumps({
                "model": target_model,
                "messages": messages,
                "stream": True,
                "options": {"temperature": temperature},
                "keep_alive": -1
            }).encode("utf-8")

            def _ollama_stream_worker() -> None:
                try:
                    req = urllib.request.Request(
                        url,
                        data=payload,
                        headers={"Content-Type": "application/json", "User-Agent": "Astra-Client"},
                        method="POST"
                    )
                    with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                        for line in resp:
                            if not line:
                                continue
                            try:
                                chunk = json.loads(line.decode("utf-8"))
                                token = chunk.get("message", {}).get("content", "")
                                if token:
                                    loop.call_soon_threadsafe(queue.put_nowait, token)
                            except json.JSONDecodeError:
                                continue
                except Exception as ex:
                    logger.debug(f"Ollama streaming error: {ex}")
                    worker_error.append(ex)
                finally:
                    loop.call_soon_threadsafe(queue.put_nowait, None)

            worker_task = loop.run_in_executor(None, _ollama_stream_worker)

        try:
            while True:
                token = await queue.get()
                if token is None:
                    break
                yield token
                queue.task_done()
        finally:
            await worker_task

        if worker_error:
            raise worker_error[0]

    def transcribe_audio(self, audio_data: bytes, language: Optional[str] = None) -> str:
        """Transcribes raw audio bytes via the provider's Whisper endpoint."""
        if not audio_data:
            raise LLMUnavailableError("Empty audio payload received.")
        if not self.supports_transcription:
            raise LLMUnavailableError(
                "Speech-to-text is unavailable for the current provider. "
                "Configure a Groq or OpenAI API key to enable voice input."
            )

        filename, content_type = _sniff_audio_format(audio_data)
        fields: Dict[str, str] = {"model": self.transcription_model or "", "response_format": "json"}
        if language:
            fields["language"] = language
        body, boundary = _encode_multipart(fields, "file", filename, audio_data, content_type)

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "User-Agent": "Astra-Client",
        }
        req = urllib.request.Request(self.transcription_url or "", data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                return (data.get("text") or "").strip()
        except urllib.error.HTTPError as e:
            detail = ""
            try:
                detail = e.read().decode("utf-8", errors="replace")
            except Exception:
                pass
            raise LLMUnavailableError(f"Transcription failed (HTTP {e.code}): {detail}") from e
        except Exception as e:
            raise LLMUnavailableError(f"Transcription error: {e}") from e

    async def transcribe_audio_async(self, audio_data: bytes, language: Optional[str] = None) -> str:
        """Non-blocking wrapper around :meth:`transcribe_audio`."""
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, lambda: self.transcribe_audio(audio_data, language))

    async def parse_intent_llm(self, user_query: str) -> Optional[Dict[str, Any]]:
        """Optional LLM intent parsing helper; returns None if offline or invalid."""
        if not self.is_available():
            return None
        system_prompt = (
            "You are the Astra Operating Runtime Intent Parser. "
            "Analyze the user request and map it to a structured JSON object with keys:\n"
            "- domain: one of ['browser', 'git', 'linux', 'files', 'terminal', 'ide', 'general']\n"
            "- action: specific action string (e.g. 'open', 'search', 'volume', 'status', 'write_file', 'query')\n"
            "- parameters: key-value dictionary of parameters extracted from the query\n"
            "Return ONLY raw JSON, with no markdown code fences or conversational text."
        )
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_query}
        ]
        try:
            raw_response = await self.chat_async(messages, temperature=0.1)
            raw_clean = raw_response.strip()
            if raw_clean.startswith("```"):
                lines = raw_clean.split("\n")
                if lines[0].startswith("```"):
                    lines = lines[1:]
                if lines and lines[-1].startswith("```"):
                    lines = lines[:-1]
                raw_clean = "\n".join(lines).strip()
            return json.loads(raw_clean)
        except Exception:
            return None


# Backwards compatibility alias
LocalLLMClient = UnifiedLLMClient

_llm_client_instance: Optional[UnifiedLLMClient] = None


def get_llm_client() -> UnifiedLLMClient:
    """Returns singleton Unified LLM Client instance."""
    global _llm_client_instance
    if _llm_client_instance is None:
        _llm_client_instance = UnifiedLLMClient()
    return _llm_client_instance


def reset_llm_client() -> UnifiedLLMClient:
    """Rebuilds LLM client instance with latest config."""
    global _llm_client_instance
    _llm_client_instance = UnifiedLLMClient()
    return _llm_client_instance
