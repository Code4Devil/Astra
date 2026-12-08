"""
Deterministic fast router for simple Full Astra Mode voice commands.

Common requests (Spotify playback, opening an app) are matched locally and sent
straight to their actuator, skipping the multi-second reasoning roundtrip.
Anything that does not match exactly falls through to the normal reasoning engine.
"""

from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

_KNOWN_APPS = {
    "spotify",
    "code",
    "code-oss",
    "vscode",
    "vscodium",
    "codium",
    "cursor",
    "zed",
    "terminal",
    "kitty",
    "alacritty",
    "discord",
    "telegram",
    "files",
    "nautilus",
    "settings",
    "obs",
    "vlc",
    "antigravity",
    "firefox",
    "zen",
    "chrome",
    "chromium",
}


def route_fast_command(text: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    """Returns (tool_name, arguments) for a simple command, or None."""
    command = (text or "").strip().strip("\"'")
    if not command:
        return None
    low = re.sub(r"[.!?]+$", "", command.lower().strip())

    # Spotify transport controls
    if re.fullmatch(r"(?:pause|hold)(?:\s+(?:the\s+)?(?:music|song|playback|it))?", low):
        return "spotify_control", {"action": "pause"}
    if re.fullmatch(
        r"(?:resume|continue|unpause|start)(?:\s+(?:the\s+)?(?:music|song|playback|it))?",
        low,
    ):
        return "spotify_control", {"action": "resume"}
    if re.fullmatch(r"(?:next|next song|next track|skip(?:\s+(?:this\s+)?(?:song|track))?)", low):
        return "spotify_control", {"action": "next"}
    if re.fullmatch(
        r"(?:previous|prev|previous song|previous track|go back|last song)",
        low,
    ):
        return "spotify_control", {"action": "previous"}
    if re.fullmatch(r"(?:stop)(?:\s+(?:the\s+)?(?:music|song|playback|it))?", low):
        return "spotify_control", {"action": "stop"}
    if re.fullmatch(r"(?:like|favorite|favourite|heart)(?:\s+this)?(?:\s+(?:song|track))?", low):
        return "spotify_control", {"action": "like"}
    if re.fullmatch(
        r"(?:what(?:'s| is) (?:playing|this song|the song)"
        r"|what song is (?:this|playing)|current song|what(?:'s| is) on)",
        low,
    ):
        return "spotify_control", {"action": "current"}

    # Play a specific song, optionally "by <artist>"
    match = re.match(
        r"^(?:play|put on|start playing)\s+(.+?)(?:\s+by\s+(.+))?$",
        command,
        re.IGNORECASE,
    )
    if match:
        query = match.group(1).strip().strip("\"'")
        artist = (match.group(2) or "").strip().strip("\"'")
        query = re.sub(r"\s+(?:on spotify|please)$", "", query, flags=re.IGNORECASE)
        if query and query.lower() not in _KNOWN_APPS:
            return "spotify_control", {"action": "play", "query": query, "artist": artist}

    # Open a well-known desktop app (ambiguous names go to the LLM instead)
    open_match = re.fullmatch(
        r"(?:open|launch|start)\s+(?:the\s+)?([a-z0-9._-]+(?:\s+[a-z0-9._-]+)?)",
        low,
    )
    if open_match:
        name = open_match.group(1).strip()
        if name in _KNOWN_APPS or name.split()[0] in _KNOWN_APPS:
            return "app_launch", {"app_name": name}

    return None


def fast_reply(tool_name: str, arguments: Dict[str, Any], result: Dict[str, Any]) -> str:
    """Builds a short spoken confirmation from a fast-path tool result."""
    for key in ("message", "summary", "spoken", "confirmation"):
        value = result.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()

    action = arguments.get("action")
    if tool_name == "app_launch":
        return f"Opening {arguments.get('app_name', 'the app')}."
    if action == "play":
        title = arguments.get("query", "the song")
        artist = arguments.get("artist")
        return f"Playing {title}." + (f" by {artist}." if artist else "")
    return {
        "pause": "Paused.",
        "resume": "Resuming.",
        "next": "Next song.",
        "previous": "Previous song.",
        "stop": "Stopped.",
        "like": "Liked.",
        "current": "Here's what's playing.",
    }.get(str(action), "Done.")
