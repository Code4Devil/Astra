"""
Desktop & Screen Context API Routes for Astra 2.0.

Provides endpoints to inspect active window state, query short-lived RAM OCR context,
and toggle privacy shield mode.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Optional
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from astra.api.security import SessionTokenAuth

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v2/screen", tags=["screen"])


class PrivacyToggleRequest(BaseModel):
    privacy_mode: bool = Field(description="Enable or disable screen privacy shield")


@router.get("/context", dependencies=[Depends(SessionTokenAuth())])
async def get_screen_context(request: Request):
    """
    Returns the active window context and short-lived locally extracted OCR text from RAM.
    """
    screen_engine = getattr(request.app.state, "screen_engine", None)
    hyprland_listener = getattr(request.app.state, "hyprland_listener", None)

    active_win = {}
    if hyprland_listener:
        active_win = hyprland_listener.query_active_window()

    ocr_text = ""
    captured_at = datetime.now(timezone.utc).isoformat()
    is_sensitive = False

    if screen_engine:
        latest = screen_engine.get_latest_context()
        if latest:
            ocr_text = latest.extracted_text
            is_sensitive = latest.is_sensitive
            captured_at = datetime.fromtimestamp(latest.timestamp, tz=timezone.utc).isoformat()

    win_class = active_win.get("class", "unknown")
    win_title = active_win.get("title", "")
    workspace = active_win.get("workspace", {}).get("id", 1) if isinstance(active_win.get("workspace"), dict) else 1

    return {
        "active_window": {
            "class": win_class,
            "title": "[REDACTED]" if is_sensitive else win_title,
            "workspace": workspace,
            "is_blacklisted": is_sensitive,
        },
        "ocr_context": ocr_text,
        "captured_at": captured_at,
    }


@router.post("/privacy", dependencies=[Depends(SessionTokenAuth())])
async def toggle_privacy_mode(payload: PrivacyToggleRequest, request: Request):
    """
    Toggles active privacy mode (disabling vision capture or forcing redaction).
    """
    screen_engine = getattr(request.app.state, "screen_engine", None)
    privacy_guard = getattr(request.app.state, "privacy_guard", None)

    if privacy_guard:
        if payload.privacy_mode:
            # Force shield by adding universal wildcard or flag
            privacy_guard._privacy_shield_active = True
        else:
            privacy_guard._privacy_shield_active = False

    status = "shield_active" if payload.privacy_mode else "active"
    return {
        "privacy_mode": payload.privacy_mode,
        "indicator_status": status,
    }
