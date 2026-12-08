"""
System & Diagnostics REST Endpoints for Astra 2.0.
"""

from typing import Any, Dict
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel

from astra.api.security import SessionTokenAuth

router = APIRouter(prefix="/api/v2/system", tags=["system"])


class HealthResponse(BaseModel):
    status: str
    uptime_seconds: float
    memory_rss_mb: float
    cpu_percent: float
    llm_provider: str
    primary_model: str
    stt_engine: str
    tts_engine: str
    event_bus_running: bool
    pending_events: int


@router.get("/health", response_model=HealthResponse)
async def get_system_health(
    request: Request,
    _auth: str = Depends(SessionTokenAuth()),
) -> HealthResponse:
    """
    Returns live daemon health metrics, system resource utilization,
    configured AI models, and internal event queue state.
    """
    lifecycle = getattr(request.app.state, "lifecycle", None)
    settings = getattr(request.app.state, "settings", None)

    diag: Dict[str, Any] = {}
    if lifecycle:
        diag = lifecycle.get_system_diagnostics()

    provider = settings.ai.provider if settings else "openai"
    primary_model = settings.ai.primary_model if settings else "gpt-4o"
    stt_engine = f"faster-whisper:{settings.voice.stt_model_size}" if settings else "faster-whisper:base.en"
    tts_engine = f"piper:{settings.voice.tts_voice}" if settings else "piper:en_US-lessac-medium"

    return HealthResponse(
        status=diag.get("status", "healthy"),
        uptime_seconds=diag.get("uptime_seconds", 0.0),
        memory_rss_mb=diag.get("memory_rss_mb", 0.0),
        cpu_percent=diag.get("cpu_percent", 0.0),
        llm_provider=provider,
        primary_model=primary_model,
        stt_engine=stt_engine,
        tts_engine=tts_engine,
        event_bus_running=diag.get("event_bus_running", False),
        pending_events=diag.get("pending_events", 0),
    )


@router.get("/metrics")
async def get_system_metrics(
    request: Request,
    _auth: str = Depends(SessionTokenAuth()),
) -> Dict[str, Any]:
    """Returns detailed diagnostics, event bus queue counters, and dead-letter statistics."""
    lifecycle = getattr(request.app.state, "lifecycle", None)
    event_bus = getattr(request.app.state, "event_bus", None)

    dead_letters = []
    if event_bus:
        dead_letters = [dl.to_dict() for dl in event_bus.get_dead_letters(limit=20)]

    diag = lifecycle.get_system_diagnostics() if lifecycle else {}

    return {
        "diagnostics": diag,
        "dead_letters_count": len(dead_letters),
        "recent_dead_letters": dead_letters,
    }
