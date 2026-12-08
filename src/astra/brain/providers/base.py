"""
Base LLM Provider Interface for Astra 2.0.

Provides provider-agnostic abstractions for conversational reasoning and
standardized OpenAI-compatible tool/function execution.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, AsyncGenerator, Dict, List, Optional, Union
import uuid


@dataclass
class ToolCall:
    """Represents a structured function call emitted by the language model."""
    id: str = field(default_factory=lambda: f"call_{uuid.uuid4().hex[:8]}")
    name: str = ""
    arguments: Dict[str, Any] = field(default_factory=dict)


@dataclass
class LLMResponse:
    """Complete non-streaming response from the AI provider."""
    message_id: str = field(default_factory=lambda: f"msg_{uuid.uuid4().hex[:8]}")
    content: Optional[str] = None
    tool_calls: List[ToolCall] = field(default_factory=list)
    finish_reason: str = "stop"  # stop, tool_calls, length
    model: str = ""
    usage: Dict[str, int] = field(default_factory=dict)


@dataclass
class LLMStreamChunk:
    """Incremental chunk emitted during streaming token generation."""
    delta_content: Optional[str] = None
    tool_calls: List[ToolCall] = field(default_factory=list)
    is_final: bool = False
    finish_reason: Optional[str] = None


class BaseLLMProvider(ABC):
    """Abstract interface governing all cloud and local reasoning models."""

    def __init__(
        self,
        name: str,
        primary_model: str,
        fast_model: str,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
    ):
        self.name = name
        self.primary_model = primary_model
        self.fast_model = fast_model
        self.api_key = api_key
        self.base_url = base_url

    @abstractmethod
    async def generate_response(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        tool_choice: Optional[Union[str, Dict[str, Any]]] = None,
        model: Optional[str] = None,
        temperature: float = 0.2,
        max_tokens: int = 4096,
    ) -> LLMResponse:
        """Generates a complete response, potentially containing one or more tool calls."""
        pass

    @abstractmethod
    async def stream_response(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        tool_choice: Optional[Union[str, Dict[str, Any]]] = None,
        model: Optional[str] = None,
        temperature: float = 0.2,
        max_tokens: int = 4096,
    ) -> AsyncGenerator[LLMStreamChunk, None]:
        """Streams response tokens and tool call fragments incrementally."""
        pass

    def _generate_mock_response(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]],
    ) -> LLMResponse:
        """Deterministic mock response for offline automated testing across all providers."""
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
