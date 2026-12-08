"""
Local Ollama LLM Provider for Astra 2.0.

Provides offline, private local AI inference via Ollama's HTTP daemon.
"""

from __future__ import annotations

import json
import logging
from typing import Any, AsyncGenerator, Dict, List, Optional, Union
try:
    import httpx
except ImportError:
    import httpx2 as httpx

from astra.brain.providers.base import (
    BaseLLMProvider,
    LLMResponse,
    LLMStreamChunk,
    ToolCall,
)

logger = logging.getLogger("astra.brain.providers.ollama")


class OllamaProvider(BaseLLMProvider):
    """Client for local Ollama server running on Linux desktop."""

    def __init__(
        self,
        base_url: str = "http://localhost:11434",
        primary_model: str = "qwen2.5:3b",
        fast_model: str = "qwen2.5:1.5b",
    ):
        super().__init__(
            name="ollama",
            primary_model=primary_model,
            fast_model=fast_model,
            api_key=None,
            base_url=base_url.rstrip("/"),
        )

    def _sanitize_messages(self, messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Normalizes message arguments to Python dicts for Ollama compatibility."""
        sanitized = []
        for m in messages:
            msg = dict(m)
            if "tool_calls" in msg and isinstance(msg["tool_calls"], list):
                new_calls = []
                for tc in msg["tool_calls"]:
                    tc_copy = dict(tc)
                    fn = dict(tc_copy.get("function", {}))
                    args = fn.get("arguments")
                    if isinstance(args, str):
                        try:
                            fn["arguments"] = json.loads(args)
                        except Exception:
                            fn["arguments"] = {}
                    tc_copy["function"] = fn
                    new_calls.append(tc_copy)
                msg["tool_calls"] = new_calls
            sanitized.append(msg)
        return sanitized

    async def generate_response(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        tool_choice: Optional[Union[str, Dict[str, Any]]] = None,
        model: Optional[str] = None,
        temperature: float = 0.7,
        max_tokens: int = 4096,
    ) -> LLMResponse:
        """Dispatches request to /api/chat endpoint."""
        if self.api_key == "mock" or getattr(self, "mock_mode", False):
            return self._generate_mock_response(messages, tools)

        target_model = model or self.primary_model
        payload: Dict[str, Any] = {
            "model": target_model,
            "messages": self._sanitize_messages(messages),
            "stream": False,
            "options": {"temperature": temperature, "num_predict": max_tokens},
        }
        if tools:
            payload["tools"] = tools

        url = f"{self.base_url}/api/chat"
        async with httpx.AsyncClient() as client:
            try:
                resp = await client.post(url, json=payload, timeout=90.0)
                resp.raise_for_status()
                data = resp.json()
                msg = data.get("message", {})

                tool_calls: List[ToolCall] = []
                for idx, tc in enumerate(msg.get("tool_calls", [])):
                    fn = tc.get("function", {})
                    tool_calls.append(
                        ToolCall(
                            id=f"ollama_{idx}",
                            name=fn.get("name", ""),
                            arguments=fn.get("arguments", {}),
                        )
                    )

                return LLMResponse(
                    content=msg.get("content"),
                    tool_calls=tool_calls,
                    finish_reason="stop" if not tool_calls else "tool_calls",
                    model=target_model,
                )
            except Exception as exc:
                logger.warning("Ollama local inference failed: %s", exc)
                return LLMResponse(
                    content=f"Local Ollama inference unavailable: {exc}",
                    finish_reason="error",
                    model=target_model,
                )

    async def stream_response(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        tool_choice: Optional[Union[str, Dict[str, Any]]] = None,
        model: Optional[str] = None,
        temperature: float = 0.7,
        max_tokens: int = 4096,
    ) -> AsyncGenerator[LLMStreamChunk, None]:
        """Streams tokens from Ollama /api/chat line-by-line."""
        if self.api_key == "mock" or getattr(self, "mock_mode", False):
            resp = self._generate_mock_response(messages, tools)
            if resp.content:
                for word in resp.content.split():
                    yield LLMStreamChunk(delta_content=f"{word} ")
            yield LLMStreamChunk(tool_calls=resp.tool_calls, is_final=True, finish_reason=resp.finish_reason)
            return

        target_model = model or self.primary_model
        payload = {
            "model": target_model,
            "messages": self._sanitize_messages(messages),
            "stream": True,
            "options": {"temperature": temperature, "num_predict": max_tokens},
        }
        if tools:
            payload["tools"] = tools
        url = f"{self.base_url}/api/chat"

        async with httpx.AsyncClient() as client:
            async with client.stream("POST", url, json=payload, timeout=90.0) as resp:
                resp.raise_for_status()
                async for line in resp.aiter_lines():
                    if not line:
                        continue
                    try:
                        data = json.loads(line)
                        msg = data.get("message", {})
                        done = data.get("done", False)
                        stream_tool_calls: List[ToolCall] = []
                        for idx, tc in enumerate(msg.get("tool_calls") or []):
                            fn = tc.get("function", {})
                            stream_tool_calls.append(
                                ToolCall(
                                    id=str(tc.get("id") or f"ollama_stream_{idx}"),
                                    name=str(fn.get("name") or ""),
                                    arguments=(
                                        fn.get("arguments")
                                        if isinstance(fn.get("arguments"), dict)
                                        else {}
                                    ),
                                )
                            )
                        yield LLMStreamChunk(
                            delta_content=msg.get("content"),
                            tool_calls=stream_tool_calls,
                            is_final=done,
                            finish_reason="tool_calls" if stream_tool_calls else ("stop" if done else None),
                        )
                    except json.JSONDecodeError:
                        continue
