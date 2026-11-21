"""
Intent Engine for Astra Brain Subsystem.
Parses natural language queries into structured Intents and actions.

The parser is deterministic (no LLM required) and tolerant of natural spoken
phrasing, e.g. "open the browser", "turn the volume up to 50", "launch firefox",
"make a file /tmp/notes.txt with content hello".
"""

import re
from typing import Any, Dict, List, Optional, Tuple

from astra.models.schemas import Intent
from astra.utils.logging import setup_logger

logger = setup_logger("astra.brain.intent")

# Leading filler words stripped before matching (e.g. "hey astra, open the browser").
FILLER_PREFIXES: Tuple[str, ...] = (
    "hey astra", "ok astra", "okay astra", "hi astra", "astra",
    "hey", "okay", "ok", "please", "kindly",
    "can you", "could you", "would you", "will you", "i want you to",
)

# Trigger phrase sets, ordered longest-first so the most specific match wins.
GIT_STATUS = ("check git status", "git check status", "check get status", "git status", "get status")
GIT_COMMIT = ("git commit", "commit changes", "commit")
GIT_PUSH = ("git push", "push to remote", "push")

BROWSER_SEARCH = (
    "open the browser and search for", "open browser and search for",
    "open the web browser and search for", "open the browser and search",
    "open browser and search", "open the browser and google",
    "open browser and google", "search the web for", "search web for",
    "search the web", "search web", "search for", "search",
    "google for", "google", "look up", "look for", "find information on",
)
BROWSER_OPEN = (
    "open the web browser", "open up the web browser", "launch web browser",
    "open web browser", "open the browser", "open up the browser",
    "launch the browser", "start the browser", "open up browser",
    "open browser", "launch browser", "start browser",
)

OPEN_APP = (
    "open the application", "launch the application", "start the application",
    "open application", "launch application", "start application",
    "open the app", "launch the app", "start the app", "open app",
    "launch", "start", "open",
)

VOLUME = (
    "turn up the volume to", "turn down the volume to",
    "turn the volume up to", "turn the volume down to",
    "increase the volume to", "decrease the volume to",
    "set the volume to", "change the volume to", "lower the volume to",
    "raise the volume to", "turn volume up to", "turn volume down to",
    "set volume to", "set the volume", "change volume to", "lower volume to",
    "set volume", "volume up to", "volume down to", "volume to",
)

NOTIFY = (
    "send a notification", "show a notification", "send notification",
    "show notification", "notify me that", "notify me", "notify",
)

MEDIA_PLAY = (
    "play music on spotify", "play on spotify", "play song on spotify",
    "play track on spotify", "open spotify and play", "play music",
    "play a song", "play songs", "resume music", "resume playing",
    "start playing music", "play spotify", "play",
)
MEDIA_PAUSE = (
    "pause music on spotify", "pause spotify", "pause the music",
    "pause music", "pause song", "stop the music", "stop music", "pause",
)
MEDIA_NEXT = (
    "next song on spotify", "next track on spotify", "next song",
    "next track", "skip song", "skip track", "next",
)
MEDIA_PREV = (
    "previous song on spotify", "previous track on spotify", "previous song",
    "previous track", "last song", "previous",
)

WRITE_FILE_PREFIXES = (
    "create a new file", "create new file", "create a file", "create file",
    "make a new file", "make new file", "make a file", "make file",
    "write a new file", "write a new file", "write a file", "write file",
    "new file",
)
WRITE_FILE_SEPARATORS = (
    "with the content", "with content", "with the text", "with text",
    "containing", "that says", "saying",
)

DELETE_FILE = (
    "delete the file", "remove the file", "erase the file", "delete file",
    "remove file", "erase file", "delete", "remove",
)

REMEMBER = (
    "remember that", "keep in mind that", "make a note that",
    "don't forget that", "note that", "remember",
)
PREFERENCE = (
    "my preference is", "i really like", "i prefer", "i love", "i like",
)
PROJECT = (
    "i'm working on", "i am working on", "my project is",
    "i'm building", "i am building", "working on",
)
ROLE = ("my role is", "i work as")

CLEAR_MEMORY = (
    "clear all memory", "clear all memories", "clear memory", "clear memories",
    "wipe memory", "wipe memories", "reset memory", "forget everything",
    "forget all memories",
)

TERMINAL = (
    "run the command", "execute the command", "run command", "execute command",
    "terminal command", "exec", "shell",
)


def _sorted_longest_first(phrases: Tuple[str, ...]) -> List[str]:
    return sorted(phrases, key=len, reverse=True)


def _starts_with_any(low_text: str, phrases: Tuple[str, ...]) -> bool:
    return any(low_text.startswith(p) for p in phrases)


def _strip_first_prefix(text: str, phrases: Tuple[str, ...]) -> str:
    """Removes the longest matching trigger phrase and trims surrounding noise."""
    low = text.lower()
    for p in _sorted_longest_first(phrases):
        if low.startswith(p):
            return text[len(p):].strip(" ,.:;-")
    return text.strip(" ,.:;-")


def _find_first_occurrence(text: str, phrases: Tuple[str, ...]) -> Tuple[int, Optional[str]]:
    """Returns (index, phrase) for the earliest occurring phrase, else (-1, None)."""
    low = text.lower()
    best_idx, best_phrase = -1, None
    for p in phrases:
        idx = low.find(p)
        if idx != -1 and (best_idx == -1 or idx < best_idx):
            best_idx, best_phrase = idx, p
    return best_idx, best_phrase


class IntentEngine:
    """Parses user requests into structured Intent objects."""

    def __init__(self) -> None:
        pass

    def _strip_fillers(self, text: str) -> str:
        """Removes polite leading fillers so spoken phrases match the same rules."""
        cleaned = text.strip().strip('"\'')
        changed = True
        while changed and cleaned:
            changed = False
            low = cleaned.lower()
            for filler in FILLER_PREFIXES:
                if low == filler:
                    return ""
                if low.startswith(filler + " ") or low.startswith(filler + ","):
                    cleaned = cleaned[len(filler):].lstrip(" ,.!?-").strip()
                    changed = True
                    break
        return cleaned

    def parse(self, raw_input: str) -> Intent:
        """Parses raw text/voice string into Intent."""
        text = self._strip_fillers(raw_input.strip())
        lower_text = text.lower().rstrip(" .!?")

        logger.info(f"Parsing intent for input: '{text}'")

        # --- Git ---------------------------------------------------------------
        if _starts_with_any(lower_text, GIT_STATUS):
            return Intent(raw_input=raw_input, domain="git", action="status", parameters={})

        if _starts_with_any(lower_text, GIT_COMMIT):
            message = _strip_first_prefix(text, GIT_COMMIT) or "Auto commit by Astra"
            return Intent(raw_input=raw_input, domain="git", action="commit", parameters={"message": message})

        if _starts_with_any(lower_text, GIT_PUSH):
            return Intent(raw_input=raw_input, domain="git", action="push", parameters={})

        # --- Browser -----------------------------------------------------------
        if _starts_with_any(lower_text, BROWSER_SEARCH):
            query = _strip_first_prefix(text, BROWSER_SEARCH)
            return Intent(raw_input=raw_input, domain="browser", action="search", parameters={"query": query or text})

        if _starts_with_any(lower_text, BROWSER_OPEN):
            return Intent(raw_input=raw_input, domain="browser", action="open", parameters={"url": "https://google.com"})

        # --- Linux desktop -----------------------------------------------------
        if _starts_with_any(lower_text, OPEN_APP):
            app_name = _strip_first_prefix(text, OPEN_APP)
            return Intent(raw_input=raw_input, domain="linux", action="open_app", parameters={"app_name": app_name})

        if _starts_with_any(lower_text, VOLUME):
            remainder = _strip_first_prefix(text, VOLUME)
            match = re.search(r"\d{1,3}", remainder)
            level = match.group(0) if match else ""
            return Intent(raw_input=raw_input, domain="linux", action="volume", parameters={"level": level})

        if _starts_with_any(lower_text, NOTIFY):
            msg = _strip_first_prefix(text, NOTIFY)
            return Intent(raw_input=raw_input, domain="linux", action="notifications", parameters={"message": msg})

        # --- Media & Spotify ---------------------------------------------------
        if _starts_with_any(lower_text, MEDIA_PLAY):
            q = _strip_first_prefix(text, MEDIA_PLAY)
            return Intent(raw_input=raw_input, domain="linux", action="media", parameters={"command": "play", "query": q})

        if _starts_with_any(lower_text, MEDIA_PAUSE):
            return Intent(raw_input=raw_input, domain="linux", action="media", parameters={"command": "pause"})

        if _starts_with_any(lower_text, MEDIA_NEXT):
            return Intent(raw_input=raw_input, domain="linux", action="media", parameters={"command": "next"})

        if _starts_with_any(lower_text, MEDIA_PREV):
            return Intent(raw_input=raw_input, domain="linux", action="media", parameters={"command": "previous"})

        # --- Files -------------------------------------------------------------
        if _starts_with_any(lower_text, WRITE_FILE_PREFIXES):
            idx, sep = _find_first_occurrence(text, WRITE_FILE_SEPARATORS)
            if idx >= 0 and sep:
                filepath = _strip_first_prefix(text[:idx], WRITE_FILE_PREFIXES)
                content = text[idx + len(sep):].strip()
            else:
                filepath = _strip_first_prefix(text, WRITE_FILE_PREFIXES)
                content = ""
            return Intent(
                raw_input=raw_input,
                domain="files",
                action="write_file",
                parameters={"filepath": filepath, "content": content}
            )

        if _starts_with_any(lower_text, DELETE_FILE):
            filepath = _strip_first_prefix(text, DELETE_FILE)
            return Intent(raw_input=raw_input, domain="files", action="delete_file", parameters={"filepath": filepath})

        # --- Memory ------------------------------------------------------------
        if _starts_with_any(lower_text, REMEMBER):
            fact = _strip_first_prefix(text, REMEMBER)
            return Intent(raw_input=raw_input, domain="memory", action="remember", parameters={"fact": fact})

        if lower_text.startswith("my name is "):
            name = text[11:].strip().strip(".!?,")
            return Intent(raw_input=raw_input, domain="memory", action="set_name", parameters={"name": name})

        if _starts_with_any(lower_text, PREFERENCE):
            pref = _strip_first_prefix(text, PREFERENCE).strip(".!?,")
            return Intent(raw_input=raw_input, domain="memory", action="set_preference", parameters={"preference": pref})

        if _starts_with_any(lower_text, PROJECT):
            proj = _strip_first_prefix(text, PROJECT).strip(".!?,")
            return Intent(raw_input=raw_input, domain="memory", action="set_project", parameters={"project": proj})

        if _starts_with_any(lower_text, ROLE):
            role = _strip_first_prefix(text, ROLE).strip(".!?,")
            return Intent(raw_input=raw_input, domain="memory", action="set_role", parameters={"role": role})

        if lower_text in CLEAR_MEMORY:
            return Intent(raw_input=raw_input, domain="memory", action="clear", parameters={})

        # --- Terminal ----------------------------------------------------------
        if _starts_with_any(lower_text, TERMINAL):
            cmd = _strip_first_prefix(text, TERMINAL)
            return Intent(raw_input=raw_input, domain="terminal", action="execute", parameters={"command": cmd})

        # Fallback general intent
        return Intent(raw_input=raw_input, domain="general", action="query", parameters={"text": text})
