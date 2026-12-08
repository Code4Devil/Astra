"""
OpenAI-Compatible AI Provider for Astra 2.0.

Communicates with OpenAI, Groq, Gemini, and OpenRouter via their standard
OpenAI REST chat completions protocol with native tool-calling support.
"""

from __future__ import annotations

import asyncio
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

logger = logging.getLogger("astra.brain.providers.openai")


class OpenAIProvider(BaseLLMProvider):
    """
    Client for OpenAI-compatible Chat Completions API with tool calling support.
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        base_url: str = "https://api.openai.com/v1",
        primary_model: str = "gpt-4o",
        fast_model: str = "gpt-4o-mini",
        client: Optional[httpx.AsyncClient] = None,
    ):
        super().__init__(
            name="openai",
            primary_model=primary_model,
            fast_model=fast_model,
            api_key=api_key,
            base_url=base_url.rstrip("/"),
        )
        self._client = client

    def _get_headers(self) -> Dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    async def generate_response(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        tool_choice: Optional[Union[str, Dict[str, Any]]] = None,
        model: Optional[str] = None,
        temperature: float = 0.7,
        max_tokens: int = 4096,
    ) -> LLMResponse:
        """Dispatches chat completions request and parses content and tool calls."""
        # Offline mock handler for unit tests
        if self.api_key == "mock" or getattr(self, "mock_mode", False):
            return self._generate_mock_response(messages, tools)

        if not self.api_key:
            raise RuntimeError("No OpenAI API key configured.")

        target_model = model or self.primary_model
        payload: Dict[str, Any] = {
            "model": target_model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = tool_choice or "auto"

        url = f"{self.base_url}/chat/completions"

        async def _do_post(c: httpx.AsyncClient) -> httpx.Response:
            for attempt in range(2):
                res = await c.post(url, json=payload, headers=self._get_headers(), timeout=30.0)
                if res.status_code == 429:
                    retry_after = 2.0
                    try:
                        retry_after = float(res.headers.get("retry-after", "2.0"))
                    except Exception:
                        pass
                    # If retry-after is excessive (> 10s, e.g. daily/hourly quota reached), DO NOT sleep for minutes/hours!
                    # Fail immediately so ReasoningEngine can switch to local Ollama or notify the user.
                    if retry_after > 10.0 or attempt >= 1:
                        logger.warning(
                            "Rate limit (429) hit with retry-after=%.1fs (attempt %d/2). Aborting to trigger failover.",
                            retry_after, attempt + 1
                        )
                        res.raise_for_status()
                        return res
                    wait_time = max(retry_after, 1.5)
                    logger.warning("Rate limit (429) hit (attempt %d/2), retrying in %.1fs...", attempt + 1, wait_time)
                    await asyncio.sleep(wait_time)
                    continue
                return res
            return res

        if self._client:
            resp = await _do_post(self._client)
        else:
            async with httpx.AsyncClient() as client:
                resp = await _do_post(client)

        if resp.status_code != 200:
            logger.error("OpenAI API request failed [%d]: %s", resp.status_code, resp.text)
            resp.raise_for_status()

        data = resp.json()
        choice = data.get("choices", [{}])[0]
        message = choice.get("message", {})
        finish_reason = choice.get("finish_reason", "stop")

        tool_calls: List[ToolCall] = []
        raw_tools = message.get("tool_calls", [])
        for rt in raw_tools:
            fn = rt.get("function", {})
            name = fn.get("name", "")
            raw_args = fn.get("arguments", "{}")
            try:
                args = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
            except json.JSONDecodeError:
                args = {}
            tool_calls.append(
                ToolCall(
                    id=rt.get("id", f"call_{len(tool_calls)}"),
                    name=name,
                    arguments=args,
                )
            )

        return LLMResponse(
            message_id=data.get("id", ""),
            content=message.get("content"),
            tool_calls=tool_calls,
            finish_reason=finish_reason,
            model=data.get("model", target_model),
            usage=data.get("usage", {}),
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
        """Streams response tokens line-by-line via Server-Sent Events."""
        if self.api_key == "mock" or getattr(self, "mock_mode", False):
            resp = self._generate_mock_response(messages, tools)
            if resp.content:
                for word in resp.content.split():
                    yield LLMStreamChunk(delta_content=f"{word} ")
            yield LLMStreamChunk(tool_calls=resp.tool_calls, is_final=True, finish_reason=resp.finish_reason)
            return

        target_model = model or self.primary_model
        payload: Dict[str, Any] = {
            "model": target_model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": True,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = tool_choice or "auto"

        url = f"{self.base_url}/chat/completions"

        async with httpx.AsyncClient() as client:
            async with client.stream("POST", url, json=payload, headers=self._get_headers(), timeout=60.0) as resp:
                resp.raise_for_status()
                partial_tools: Dict[int, Dict[str, Any]] = {}
                final_sent = False
                async for line in resp.aiter_lines():
                    line = line.strip()
                    if not line or not line.startswith("data: "):
                        continue
                    if line == "data: [DONE]":
                        yield LLMStreamChunk(
                            tool_calls=self._finish_partial_tools(partial_tools),
                            is_final=True,
                            finish_reason="tool_calls" if partial_tools else "stop",
                        )
                        final_sent = True
                        break
                    raw_json = line[6:]
                    try:
                        chunk_data = json.loads(raw_json)
                        choice = chunk_data.get("choices", [{}])[0]
                        delta = choice.get("delta", {})
                        content = delta.get("content")
                        finish = choice.get("finish_reason")

                        for tool_delta in delta.get("tool_calls") or []:
                            index = int(tool_delta.get("index", 0))
                            entry = partial_tools.setdefault(
                                index,
                                {"id": "", "name": "", "arguments": ""},
                            )
                            if tool_delta.get("id"):
                                entry["id"] = tool_delta["id"]
                            fn = tool_delta.get("function") or {}
                            if fn.get("name"):
                                entry["name"] += fn["name"]
                            if fn.get("arguments"):
                                entry["arguments"] += fn["arguments"]

                        yield LLMStreamChunk(
                            delta_content=content,
                            is_final=finish is not None,
                            finish_reason=finish,
                        )
                    except json.JSONDecodeError:
                        continue

                if partial_tools and not final_sent:
                    yield LLMStreamChunk(
                        tool_calls=self._finish_partial_tools(partial_tools),
                        is_final=True,
                        finish_reason="tool_calls",
                    )

    @staticmethod
    def _finish_partial_tools(partial_tools: Dict[int, Dict[str, Any]]) -> List[ToolCall]:
        """Converts accumulated streaming tool-call fragments into ToolCall objects."""
        calls: List[ToolCall] = []
        for index in sorted(partial_tools):
            entry = partial_tools[index]
            name = str(entry.get("name") or "").strip()
            if not name:
                continue
            raw_args = entry.get("arguments") or "{}"
            try:
                arguments = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
            except json.JSONDecodeError:
                arguments = {}
            calls.append(
                ToolCall(
                    id=str(entry.get("id") or f"stream_call_{index}"),
                    name=name,
                    arguments=arguments if isinstance(arguments, dict) else {},
                )
            )
        return calls

    def _generate_mock_response(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]],
    ) -> LLMResponse:
        """Deterministic mock response for offline automated testing."""
        # If the last message was already a tool execution result, conclude the turn
        if messages and messages[-1].get("role") == "tool":
            return LLMResponse(
                content="I have verified and completed the requested action.",
                finish_reason="stop",
                model=self.primary_model,
            )

        last_msg = messages[-1].get("content", "").lower() if messages else ""

        if "delete" in last_msg and "file" in last_msg:
            return LLMResponse(
                content="I will delete the requested file.",
                tool_calls=[
                    ToolCall(
                        id="call_mock_del",
                        name="filesystem_delete",
                        arguments={"path": "/tmp/test_delete.txt", "backup_first": True},
                    )
                ],
                finish_reason="tool_calls",
                model=self.primary_model,
            )
        elif "read" in last_msg or "cat" in last_msg:
            return LLMResponse(
                content="I will read the requested file.",
                tool_calls=[
                    ToolCall(
                        id="call_mock_read",
                        name="filesystem_read",
                        arguments={"path": "/tmp/test_read.txt", "start_line": 1},
                    )
                ],
                finish_reason="tool_calls",
                model=self.primary_model,
            )
        elif "volume" in last_msg or "mute" in last_msg:
            return LLMResponse(
                content="Adjusting system volume.",
                tool_calls=[
                    ToolCall(
                        id="call_mock_vol",
                        name="linux_media_control",
                        arguments={"subsystem": "volume", "action": "set", "value": "50%"},
                    )
                ],
                finish_reason="tool_calls",
                model=self.primary_model,
            )
        else:
            return LLMResponse(
                content="I have processed your request deterministically.",
                finish_reason="stop",
                model=self.primary_model,
            )
