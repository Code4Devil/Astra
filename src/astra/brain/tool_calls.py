"""
Tool-call parsing and repair for Astra 2.0.

Language models do not always emit perfectly structured tool calls. This module:
- Parses Qwen-style textual tool calls (`<tool_call><function=...>...`)
  that some models print as plain text instead of using native tool calling.
- Repairs missing or mangled arguments (e.g. a model that puts the whole song
  request into `action` instead of filling `query` and `artist`).
- Strips raw tool-call markup so it never becomes the spoken/visible answer.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

from astra.brain.providers.base import ToolCall

logger = logging.getLogger("astra.brain.tool_calls")

SPOTIFY_ACTIONS = (
    "play",
    "pause",
    "resume",
    "next",
    "previous",
    "stop",
    "like",
    "queue",
    "current",
    "search",
    "status",
)

_FUNCTION_PATTERN = re.compile(
    r"<function\s*=\s*([A-Za-z0-9_.\-]+)\s*>(.*?)(?=</function>|</tool_call>|<tool_call>|$)",
    re.DOTALL,
)
_PARAMETER_PATTERN = re.compile(
    r"<parameter\s*=\s*([A-Za-z0-9_.\-]+)\s*>(.*?)(?=</parameter>|<parameter\s*=|</function>|$)",
    re.DOTALL,
)


def _clean_value(value: str) -> str:
    """Removes leftover tags and decorative punctuation from a parameter value."""
    text = re.sub(r"</?parameter[^>]*>", "", str(value or ""))
    text = text.replace("</function>", "").replace("</tool_call>", "")
    return text.strip().strip("\"'").strip()


def _coerce(value: Any) -> Any:
    """Coerces obvious JSON/number/boolean strings into native Python values."""
    if not isinstance(value, str):
        return value
    text = _clean_value(value)
    if not text:
        return text
    if text[0] in "{[":
        try:
            return json.loads(text)
        except Exception:
            return text
    if text.lower() in ("true", "false"):
        return text.lower() == "true"
    if re.fullmatch(r"-?\d+", text):
        return int(text)
    if re.fullmatch(r"-?\d+\.\d+", text):
        return float(text)
    return text


def parse_textual_tool_calls(
    content: Optional[str],
    allowed_names: Optional[Iterable[str]] = None,
) -> List[ToolCall]:
    """Extracts Qwen-style textual tool calls from an assistant message."""
    if not content or ("<function" not in content and "<tool_call" not in content):
        return []

    allowed = set(allowed_names) if allowed_names is not None else None
    calls: List[ToolCall] = []
    for index, match in enumerate(_FUNCTION_PATTERN.finditer(content)):
        name = match.group(1).strip()
        if not name or (allowed is not None and name not in allowed):
            continue
        body = match.group(2) or ""
        arguments: Dict[str, Any] = {}
        for param in _PARAMETER_PATTERN.finditer(body):
            key = param.group(1).strip()
            if key:
                arguments[key] = _coerce(param.group(2))
        calls.append(
            ToolCall(
                id=f"text_call_{index}_{re.sub(r'[^a-z0-9]', '', name.lower())}",
                name=name,
                arguments=arguments,
            )
        )
    if calls:
        logger.info("Recovered %d textual tool call(s) from model output.", len(calls))
    return calls


def strip_tool_markup(text: Optional[str]) -> str:
    """Removes raw tool-call markup so it never reaches the user."""
    if not text:
        return ""
    if "<tool_call" not in text and "<function=" not in text and "<parameter=" not in text:
        return text.strip()

    cleaned = re.sub(r"<tool_call>.*?(?:</tool_call>|$)", " ", text, flags=re.DOTALL)
    cleaned = re.sub(r"<function=.*?(?:</function>|$)", " ", cleaned, flags=re.DOTALL)
    cleaned = re.sub(r"</?tool_call[^>]*>", " ", cleaned)
    cleaned = re.sub(r"</?function[^>]*>", " ", cleaned)
    cleaned = re.sub(r"<parameter=[^>]*>.*?(?:</parameter>|$)", " ", cleaned, flags=re.DOTALL)
    cleaned = re.sub(r"</?parameter[^>]*>", " ", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def extract_song_request(text: str) -> Tuple[Optional[str], Optional[str]]:
    """Extracts (song title, artist) from a spoken play/queue request."""
    if not text:
        return None, None
    patterns = [
        r"\b(?:play|put on|start playing|start|begin)\s+(?:the\s+)?(?:song\s+|track\s+)?(.+?)\s+by\s+(.+?)(?:\s+on\s+spotify)?[.?!]*$",
        r"\b(?:queue|add to queue|enqueue)\s+(?:the\s+)?(?:song\s+|track\s+)?(.+?)\s+by\s+(.+?)(?:\s+on\s+spotify)?[.?!]*$",
        r"\b(?:play|put on|start playing|start|begin)\s+(?:the\s+)?(?:song\s+|track\s+)?(.+?)(?:\s+on\s+spotify)?[.?!]*$",
        r"\b(?:queue|add to queue|enqueue)\s+(?:the\s+)?(?:song\s+|track\s+)?(.+?)[.?!]*$",
    ]
    for pattern in patterns:
        match = re.search(pattern, text.strip(), re.IGNORECASE)
        if not match:
            continue
        title = _clean_value(match.group(1))
        artist = _clean_value(match.group(2)) if match.lastindex and match.lastindex >= 2 else None
        if title.lower() in (
            "music",
            "some music",
            "a song",
            "song",
            "spotify",
            "it",
            "this",
            "that",
            "something",
        ):
            return None, None
        if title:
            return title, artist or None
    return None, None


def _split_spotify_action(raw_action: str) -> Tuple[Optional[str], str]:
    """Splits a possibly-mangled action such as 'play, Karan Aujla, Falling Apart'."""
    action_text = str(raw_action or "").strip()
    if not action_text:
        return None, ""
    match = re.match(
        r"^(play|pause|resume|next|previous|stop|like|queue|current|search|status)\b[\s,;:\-]*(.*)$",
        action_text,
        re.IGNORECASE,
    )
    if match:
        return match.group(1).lower(), match.group(2).strip()
    return None, ""


def _infer_spotify_action(text: str) -> Optional[str]:
    """Infers the intended Spotify action from the user's own words."""
    lowered = (text or "").lower()
    for action in ("pause", "resume", "next", "previous", "queue", "like", "current", "search", "stop", "play"):
        if re.search(rf"\b{action}\b", lowered):
            return action
    return None


def repair_tool_arguments(
    tool_name: str,
    arguments: Optional[Dict[str, Any]],
    user_input: str = "",
) -> Dict[str, Any]:
    """Normalizes and fills missing arguments from the user's own request."""
    args = dict(arguments or {})

    if tool_name == "spotify_control":
        explicit_query = bool(str(args.get("query") or "").strip())
        action, leftover = _split_spotify_action(str(args.get("action") or ""))
        if action is None:
            action = _infer_spotify_action(user_input) or "play"

        query = str(args.get("query") or "").strip() or None
        artist = str(args.get("artist") or "").strip() or None

        # The model sometimes stuffs the whole request into `action`.
        if leftover:
            by_parts = re.split(r"\s+by\s+", leftover, maxsplit=1, flags=re.IGNORECASE)
            if len(by_parts) == 2:
                query = query or _clean_value(by_parts[0]) or None
                artist = artist or _clean_value(by_parts[1]) or None
            elif not query:
                query = _clean_value(leftover) or None

        # The user's own sentence is authoritative for the song and artist.
        song, song_artist = extract_song_request(user_input)
        if song and not explicit_query:
            query = song
            if not artist:
                artist = song_artist
        elif song and explicit_query and not artist and song_artist:
            artist = song_artist

        if query:
            query = query.strip().strip("\"'").strip()
            query = re.sub(r"\s+on\s+spotify$", "", query, flags=re.IGNORECASE).strip()
            args["query"] = query
        if artist:
            artist = artist.strip().strip("\"'").strip()
            artist = re.sub(r"\s+on\s+spotify$", "", artist, flags=re.IGNORECASE).strip()
            args["artist"] = artist
        args["action"] = action
        return {k: v for k, v in args.items() if v is not None and v != ""}

    if tool_name == "ide_control":
        action = str(args.get("action") or "").strip().lower()
        if action not in ("list_projects", "open_project", "open_file", "run_command"):
            lowered = (user_input or "").lower()
            if "run" in lowered and re.search(r"\b(test|tests|build|lint|command|script)\b", lowered):
                action = "run_command"
            elif "open" in lowered:
                action = "open_project"
            else:
                action = "list_projects"
        args["action"] = action

    return args
