"""
Chat & Autonomous Reasoning REST Endpoints for Astra 2.0.
"""

from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from astra.api.security import SessionTokenAuth

router = APIRouter(prefix="/api/v2/chat", tags=["chat"])


class ChatRequest(BaseModel):
    prompt: str = Field(description="Natural language user instruction")
    session_id: Optional[str] = Field(default=None, description="Optional session or conversation ID")
    conversation_history: Optional[List[Dict[str, Any]]] = Field(default=None)


class ChatResponse(BaseModel):
    role: str = "assistant"
    content: str
    tool_calls_executed: List[Dict[str, Any]] = Field(default_factory=list)
    steps: int = 1


@router.post("/completions", response_model=ChatResponse)
async def chat_completions(
    request: Request,
    payload: ChatRequest,
    _auth: str = Depends(SessionTokenAuth()),
) -> ChatResponse:
    """
    Executes autonomous reasoning and governed tool actions for a natural language prompt.
    """
    reasoning_engine = getattr(request.app.state, "reasoning_engine", None)
    if not reasoning_engine:
        raise HTTPException(status_code=503, detail="ReasoningEngine is not initialized on daemon.")

    result = await reasoning_engine.execute_turn(
        user_input=payload.prompt,
        conversation_history=payload.conversation_history,
    )

    return ChatResponse(
        role=result.get("role", "assistant"),
        content=result.get("content", ""),
        tool_calls_executed=result.get("tool_calls_executed", []),
        steps=result.get("steps", 1),
    )
