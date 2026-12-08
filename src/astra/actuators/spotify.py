"""
Spotify Playback Actuator for Astra 2.0.

Controls the user's real Spotify session:
- Play a named song/artist exactly through the official Web API (after a one-time
  `astra spotify login`), with an honest search fallback before linking.
- Pause, resume, skip, go back, and report what is playing.
- Like the current track (API, or Spotify's Alt+Shift+B shortcut before linking).
- Queue a song, and inspect the current playback state.
"""

from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path
import shutil
import subprocess
from typing import Any, Dict, Optional
import urllib.parse

from astra.actuators.base import BaseActuator
from astra.brain.tool_calls import repair_tool_arguments
from astra.desktop.mpris import MPRISClient
from astra.integrations.spotify.auth import SpotifyAuth
from astra.integrations.spotify.client import SpotifyAPIError, SpotifyClient

logger = logging.getLogger("astra.actuators.spotify")

LOGIN_COMMAND = "astra spotify login"


class SpotifyActuator(BaseActuator):
    """Controls Spotify playback, library likes, and the play queue."""

    name: str = "spotify_control"

    def __init__(
        self,
        auth: Optional[SpotifyAuth] = None,
        client: Optional[SpotifyClient] = None,
        mpris: Optional[MPRISClient] = None,
    ) -> None:
        self.auth = auth or SpotifyAuth()
        self.client = client or SpotifyClient(auth=self.auth)
        self.mpris = mpris or MPRISClient()

    # -------------------------------------------------------------------------
    # Local helpers
    # -------------------------------------------------------------------------

    @staticmethod
    def _spotify_process_running() -> bool:
        """Checks whether the Spotify desktop client is already running."""
        try:
            result = subprocess.run(
                ["pgrep", "-x", "spotify"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=2,
            )
            return result.returncode == 0
        except Exception:
            return False

    def _launch_spotify(self) -> Optional[int]:
        """Launches Spotify when it is not running; returns the PID when spawned."""
        if self._spotify_process_running():
            return None
        binary = shutil.which("spotify") or "/usr/bin/spotify"
        if not Path(binary).exists():
            return None
        try:
            proc = subprocess.Popen(
                [binary],
                start_new_session=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            logger.info("Launched Spotify (PID %d).", proc.pid)
            return proc.pid
        except Exception as e:
            logger.warning("Could not launch Spotify: %s", e)
            return None

    @staticmethod
    def _open_uri(uri: str) -> bool:
        """Opens a spotify: URI through the desktop handler."""
        try:
            subprocess.Popen(
                ["xdg-open", uri],
                start_new_session=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return True
        except Exception as e:
            logger.warning("Could not open Spotify URI: %s", e)
            return False

    def _focus_spotify(self) -> bool:
        """Focuses the Spotify window so keyboard shortcuts land in the player."""
        if self._spotify_process_running():
            try:
                result = subprocess.run(
                    ["hyprctl", "dispatch", "focuswindow", "class:^(?i)spotify$"],
                    capture_output=True,
                    text=True,
                    timeout=3,
                )
                if "ok" in (result.stdout or "").lower():
                    return True
            except Exception:
                pass
        return False

    def _press_like_shortcut(self) -> bool:
        """Presses Spotify's Alt+Shift+B 'Save to Your Library' shortcut."""
        if not shutil.which("wtype"):
            return False
        try:
            subprocess.run(
                ["wtype", "-M", "alt", "-M", "shift", "b", "-m", "shift", "-m", "alt"],
                timeout=5,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return True
        except Exception as e:
            logger.warning("Could not send the Spotify like shortcut: %s", e)
            return False

    async def _now_playing(self, wait_seconds: float = 4.0) -> Optional[Dict[str, Any]]:
        """Polls MPRIS briefly for the Spotify track that just started."""
        deadline = asyncio.get_running_loop().time() + wait_seconds
        last: Optional[Dict[str, Any]] = None
        while asyncio.get_running_loop().time() < deadline:
            res = await self.mpris.get_current_track(target="spotify")
            if res.get("status") == "success" and res.get("title"):
                last = {
                    "track": res.get("title"),
                    "artist": res.get("artist"),
                    "album": res.get("album"),
                    "playback_status": res.get("playback_status"),
                }
                if res.get("playback_status") in ("Playing", "Paused"):
                    return last
            await asyncio.sleep(0.5)
        return last

    # -------------------------------------------------------------------------
    # Actions
    # -------------------------------------------------------------------------

    async def execute(self, tool_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        arguments = repair_tool_arguments("spotify_control", arguments)
        action = str(arguments.get("action") or "status").strip().lower()
        query = str(arguments.get("query") or "").strip() or None
        artist = str(arguments.get("artist") or "").strip() or None
        device = str(arguments.get("device") or "").strip() or None

        try:
            if action == "play":
                return await self._play(query, artist, device)
            if action == "pause":
                return await self._transport("pause")
            if action == "resume":
                return await self._transport("resume")
            if action == "next":
                return await self._transport("next")
            if action == "previous":
                return await self._transport("previous")
            if action == "stop":
                return await self._transport("stop")
            if action == "like":
                return await self._like()
            if action == "queue":
                return await self._queue(query, artist, device)
            if action == "current":
                return await self._current()
            if action == "search":
                return await self._search(query, artist)
            if action == "status":
                return await self._status()
            return {
                "status": "error",
                "message": (
                    f"Unknown Spotify action '{action}'. Supported: play, pause, resume, "
                    "next, previous, stop, like, queue, current, search, status."
                ),
            }
        except SpotifyAPIError as e:
            return {"status": "error", "action": action, "message": str(e)}
        except Exception as e:
            logger.error("Spotify action '%s' failed: %s", action, e)
            return {"status": "error", "action": action, "message": f"Spotify action failed: {e}"}

    async def _play(
        self,
        query: Optional[str],
        artist: Optional[str],
        device: Optional[str],
    ) -> Dict[str, Any]:
        if not query:
            return {"status": "error", "action": "play", "message": "Name a song to play on Spotify."}

        if self.auth.is_authenticated():
            result = await self.client.play_track(query, artist=artist, device=device)
            now_playing = await self._now_playing(wait_seconds=5.0)
            if now_playing:
                result["now_playing"] = now_playing
            return result

        # Not linked yet: launch Spotify and show the search results for the song.
        pid = self._launch_spotify()
        if pid:
            await asyncio.sleep(2.0)
        search_text = f"{query} {artist}".strip() if artist else query
        uri = f"spotify:search:{urllib.parse.quote(search_text)}"
        opened = self._open_uri(uri)
        if not opened:
            return {
                "status": "error",
                "action": "play",
                "message": "Spotify is not linked and its search page could not be opened.",
            }
        return {
            "status": "search_opened",
            "action": "play",
            "query": query,
            "artist": artist or "",
            "pid": pid,
            "message": (
                f"Opened Spotify with search results for '{search_text}'. Link Spotify once with "
                f"'{LOGIN_COMMAND}' and Astra will start the exact song automatically from then on."
            ),
        }

    async def _transport(self, action: str) -> Dict[str, Any]:
        """Runs playback transport through MPRIS, falling back to the Web API."""
        method = {
            "pause": self.mpris.pause,
            "resume": self.mpris.play,
            "next": self.mpris.next,
            "previous": self.mpris.previous,
            "stop": self.mpris.stop,
        }[action]
        result = await method(target="spotify")
        if result.get("status") in ("success", "simulated"):
            return result
        if self.auth.is_authenticated():
            try:
                if action == "pause":
                    return await self.client.pause()
                if action == "resume":
                    return await self.client.resume()
                if action == "next":
                    return await self.client.next_track()
                if action == "previous":
                    return await self.client.previous_track()
            except SpotifyAPIError as e:
                return {"status": "error", "action": action, "message": str(e)}
        return result

    async def _like(self) -> Dict[str, Any]:
        if self.auth.is_authenticated():
            return await self.client.like_current()

        # Unlinked fallback: Spotify's built-in like shortcut, after focusing the app.
        self._focus_spotify()
        sent = self._press_like_shortcut()
        if not sent:
            return {
                "status": "error",
                "action": "like",
                "message": (
                    "Could not like the song: Spotify is not linked and the keyboard shortcut "
                    f"could not be sent. Link Spotify once with '{LOGIN_COMMAND}'."
                ),
            }
        return {
            "status": "shortcut_sent",
            "action": "like",
            "message": (
                "Focused Spotify and pressed Alt+Shift+B (Save to Your Library). "
                f"Link Spotify once with '{LOGIN_COMMAND}' for exact, verified likes."
            ),
        }

    async def _queue(
        self,
        query: Optional[str],
        artist: Optional[str],
        device: Optional[str],
    ) -> Dict[str, Any]:
        if self.auth.is_authenticated():
            return await self.client.queue_track(query=query, artist=artist, device=device)
        return {
            "status": "auth_required",
            "action": "queue",
            "message": (
                "Queueing needs Spotify linked so Astra can address the exact track. "
                f"Run '{LOGIN_COMMAND}' once, then retry."
            ),
        }

    async def _current(self) -> Dict[str, Any]:
        result = await self.mpris.get_current_track(target="spotify")
        if result.get("status") == "success" and result.get("title"):
            result["action"] = "current"
            return result
        if self.auth.is_authenticated():
            current = await self.client.currently_playing()
            if current:
                return {
                    "status": "success",
                    "action": "current",
                    "player": "Spotify",
                    "title": current["name"],
                    "artist": current.get("artist", ""),
                    "album": current.get("album", ""),
                    "playback_status": "Playing" if current.get("is_playing") else "Paused",
                }
        return {
            "status": "success",
            "action": "current",
            "player": None,
            "message": "Spotify is not running or nothing is playing.",
        }

    async def _search(self, query: Optional[str], artist: Optional[str]) -> Dict[str, Any]:
        if not query:
            return {"status": "error", "action": "search", "message": "Name a song to search for."}
        if not self.auth.is_authenticated():
            return await self._play(query, artist, None)
        results = await self.client.search_tracks(query, artist=artist)
        return {
            "status": "success",
            "action": "search",
            "results": results,
            "message": (
                f"Found {len(results)} Spotify tracks for '{query}'."
                if results
                else f"No Spotify tracks found for '{query}'."
            ),
        }

    async def _status(self) -> Dict[str, Any]:
        linked = self.auth.is_authenticated()
        current = await self._current()
        return {
            "status": "success",
            "action": "status",
            "linked": linked,
            "client_id_configured": bool(self.auth.client_id),
            "running": self._spotify_process_running(),
            "current": current if current.get("title") else None,
            "message": (
                "Spotify is linked and ready for exact playback."
                if linked
                else f"Spotify is not linked yet. Run '{LOGIN_COMMAND}' once to enable exact playback, queue, and likes."
            ),
        }
