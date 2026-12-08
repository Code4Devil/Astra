"""
Voice API Routes for Astra 2.0.

Provides endpoints for speech-to-text (faster-whisper), neural speech synthesis (Piper),
push-to-talk hardware hotkey management, and instant barge-in cancellation.
"""

from __future__ import annotations

import logging
from typing import Literal, Optional
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from astra.api.security import SessionTokenAuth

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v2/voice", tags=["voice"])


class TTSRequest(BaseModel):
    """Parameters for text-to-speech synthesis."""
    text: str = Field(description="Text to synthesize")
    voice: Optional[str] = Field(default="en_US-lessac-medium", description="Voice model name")
    play_system_audio: bool = Field(default=True, description="Whether to stream directly to PipeWire")


class HotkeyRequest(BaseModel):
    """Parameters for Push-to-Talk hardware hotkey events."""
    key: str = Field(description="Key identifier, e.g. Control_R")
    state: Literal["down", "up"] = Field(description="Hardware key state")


class FullAstraRequest(BaseModel):
    """Parameters for turning continuously-listening Full Astra Mode on or off."""
    enabled: bool = Field(description="True to listen continuously, False to stop")
    wake_word: Optional[str] = Field(
        default=None, description="Optional wake word override, e.g. 'Astra'"
    )


@router.post("/stt", dependencies=[Depends(SessionTokenAuth())])
async def transcribe_speech(request: Request):
    """
    Transcribes audio bytes in memory using faster-whisper.
    Accepts raw binary audio in request body.
    """
    voice_pipeline = getattr(request.app.state, "voice_pipeline", None)
    if not voice_pipeline:
        raise HTTPException(status_code=503, detail="Voice pipeline is not initialized")

    audio_bytes = await request.body()
    if not audio_bytes:
        raise HTTPException(status_code=400, detail="Empty audio payload")

    res = await voice_pipeline.transcribe_audio(audio_bytes)
    if res.get("status") == "error":
        raise HTTPException(status_code=500, detail=res.get("message", "Transcription failed"))

    return res


@router.post("/tts", dependencies=[Depends(SessionTokenAuth())])
async def synthesize_speech(payload: TTSRequest, request: Request):
    """
    Synthesizes speech using Piper Neural TTS and optionally plays to PipeWire sink.
    """
    voice_pipeline = getattr(request.app.state, "voice_pipeline", None)
    if not voice_pipeline:
        raise HTTPException(status_code=503, detail="Voice pipeline is not initialized")

    res = await voice_pipeline.speak_text(payload.text, play_audio=payload.play_system_audio)
    return res


@router.get("/full_astra", dependencies=[Depends(SessionTokenAuth())])
async def full_astra_status(request: Request):
    """
    Returns whether Full Astra Mode is continuously listening, plus its wake word and VAD tuning.
    """
    voice_pipeline = getattr(request.app.state, "voice_pipeline", None)
    if not voice_pipeline:
        raise HTTPException(status_code=503, detail="Voice pipeline is not initialized")

    return voice_pipeline.full_astra_status()


@router.post("/full_astra", dependencies=[Depends(SessionTokenAuth())])
async def set_full_astra(payload: FullAstraRequest, request: Request):
    """
    Starts or stops Full Astra Mode: always-on listening where speech is only acted on
    when the user addresses Astra with the wake word.
    """
    voice_pipeline = getattr(request.app.state, "voice_pipeline", None)
    if not voice_pipeline:
        raise HTTPException(status_code=503, detail="Voice pipeline is not initialized")

    if payload.wake_word:
        voice_pipeline.wake_word = payload.wake_word.strip().lower()

    return await voice_pipeline.set_full_astra(payload.enabled)


@router.post("/hotkey", dependencies=[Depends(SessionTokenAuth())])
async def handle_hotkey(payload: HotkeyRequest, request: Request):
    """
    Manages push-to-talk hotkey gating (Hold Right Ctrl) and triggers instant barge-in.
    """
    voice_pipeline = getattr(request.app.state, "voice_pipeline", None)
    if not voice_pipeline:
        raise HTTPException(status_code=503, detail="Voice pipeline is not initialized")

    res = await voice_pipeline.handle_hotkey(payload.key, payload.state)
    return res


@router.post("/interrupt", dependencies=[Depends(SessionTokenAuth())])
async def interrupt_speech(request: Request):
    """
    Instant Barge-In Interrupt: Immediately terminates any active speech playback.
    """
    voice_pipeline = getattr(request.app.state, "voice_pipeline", None)
    if not voice_pipeline:
        raise HTTPException(status_code=503, detail="Voice pipeline is not initialized")

    stopped = voice_pipeline.interrupt()
    return {"interrupted": stopped}
