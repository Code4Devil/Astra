"""
Spotify Web API playback client for Astra 2.0.

Searches the real Spotify catalogue and drives playback on the user's active
Spotify device: play a named song, pause/resume, skip, like the current track,
queue a song, and report what is playing.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
import subprocess
from typing import Any, Dict, List, Optional

import httpx

from astra.integrations.spotify.auth import SpotifyAuth

logger = logging.getLogger("astra.integrations.spotify.client")


class SpotifyAPIError(RuntimeError):
    """Raised when the Spotify Web API rejects a request."""

    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code


class SpotifyClient:
    """Async Spotify Web API client for playback and library actions."""

    BASE_URL = "https://api.spotify.com/v1"

    def __init__(self, auth: Optional[SpotifyAuth] = None) -> None:
        self.auth = auth or SpotifyAuth()

    # -------------------------------------------------------------------------
    # Low-level HTTP
    # -------------------------------------------------------------------------

    async def _send(
        self,
        method: str,
        path: str,
        token: str,
        params: Optional[Dict[str, Any]] = None,
        payload: Optional[Dict[str, Any]] = None,
    ) -> httpx.Response:
        async with httpx.AsyncClient(timeout=20.0) as http:
            return await http.request(
                method,
                f"{self.BASE_URL}{path}",
                params=params,
                json=payload,
                headers={"Authorization": f"Bearer {token}"},
            )

    async def _request(
        self,
        method: str,
        path: str,
        params: Optional[Dict[str, Any]] = None,
        payload: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Performs an authenticated API request, refreshing the token once on 401."""
        token = await self.auth.get_access_token()
        if not token:
            raise SpotifyAPIError(
                401,
                "Spotify is not linked. Run 'astra spotify login' once to enable song playback.",
            )

        response = await self._send(method, path, token, params, payload)
        if response.status_code == 401:
            token = await self.auth.get_access_token(force_refresh=True)
            if not token:
                raise SpotifyAPIError(401, "Spotify token expired. Run 'astra spotify login'.")
            response = await self._send(method, path, token, params, payload)

        if response.status_code >= 400:
            detail = ""
            try:
                body = response.json()
                error = body.get("error") or {}
                detail = error.get("message") or str(body)[:300]
            except Exception:
                detail = response.text[:300]
            raise SpotifyAPIError(response.status_code, detail or "Spotify request failed.")

        if response.status_code == 204 or not response.content:
            return {}
        try:
            return response.json()
        except Exception:
            return {}

    # -------------------------------------------------------------------------
    # Devices
    # -------------------------------------------------------------------------

    async def list_devices(self) -> List[Dict[str, Any]]:
        """Returns every Spotify Connect device currently available."""
        data = await self._request("GET", "/me/player/devices")
        return list(data.get("devices") or [])

    @staticmethod
    def _pick_device(
        devices: List[Dict[str, Any]],
        preferred: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """Picks the active device, then the preferred one, then the first available."""
        if not devices:
            return None
        if preferred:
            wanted = preferred.lower().strip()
            for device in devices:
                name = str(device.get("name") or "").lower()
                if wanted in name or name in wanted:
                    return device
        for device in devices:
            if device.get("is_active"):
                return device
        for device in devices:
            if not device.get("is_restricted"):
                return device
        return devices[0]

    async def ensure_device(self, preferred: Optional[str] = None) -> Dict[str, Any]:
        """Finds an available Spotify device, launching Spotify and waiting if needed."""
        device = self._pick_device(await self.list_devices(), preferred)
        if device:
            return device

        self.launch_spotify()
        for _ in range(12):
            await asyncio.sleep(1.0)
            device = self._pick_device(await self.list_devices(), preferred)
            if device:
                return device

        raise SpotifyAPIError(
            404,
            "No Spotify device is available. Open Spotify on the desktop and try again.",
        )

    @staticmethod
    def launch_spotify() -> None:
        """Launches the desktop Spotify client when it is not already running."""
        binary = shutil.which("spotify") or "/usr/bin/spotify"
        try:
            subprocess.Popen(
                [binary],
                start_new_session=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception as e:
            logger.warning("Could not launch Spotify: %s", e)

    # -------------------------------------------------------------------------
    # Search and playback
    # -------------------------------------------------------------------------

    async def search_tracks(self, query: str, artist: Optional[str] = None) -> List[Dict[str, Any]]:
        """Searches Spotify tracks and returns normalized results, best match first."""
        q = f"{query} {artist}".strip() if artist else query
        data = await self._request(
            "GET",
            "/search",
            params={"q": q, "type": "track", "limit": 5},
        )
        items = (data.get("tracks") or {}).get("items") or []
        results = []
        for item in items:
            artists = ", ".join(
                str(a.get("name") or "") for a in (item.get("artists") or []) if a.get("name")
            )
            results.append(
                {
                    "id": item.get("id"),
                    "name": item.get("name") or "",
                    "artist": artists,
                    "album": str((item.get("album") or {}).get("name") or ""),
                    "uri": item.get("uri") or "",
                    "url": str((item.get("external_urls") or {}).get("spotify") or ""),
                    "duration_ms": item.get("duration_ms"),
                }
            )
        return results

    async def play_track(
        self,
        query: str,
        artist: Optional[str] = None,
        device: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Searches for a song and starts it on the active Spotify device."""
        results = await self.search_tracks(query, artist)
        if not results:
            raise SpotifyAPIError(404, f"Spotify could not find a song matching '{query}'.")
        track = results[0]
        target = await self.ensure_device(device)

        await self._request(
            "PUT",
            "/me/player/play",
            params={"device_id": target["id"]},
            payload={"uris": [track["uri"]], "position_ms": 0},
        )

        label = f"'{track['name']}'"
        if track.get("artist"):
            label += f" by {track['artist']}"
        return {
            "status": "success",
            "action": "play",
            "track": track["name"],
            "artist": track.get("artist", ""),
            "album": track.get("album", ""),
            "uri": track["uri"],
            "url": track.get("url", ""),
            "device": target.get("name", ""),
            "message": f"Playing {label} on Spotify ({target.get('name', 'this device')}).",
        }

    async def pause(self) -> Dict[str, Any]:
        await self._request("PUT", "/me/player/pause")
        return {"status": "success", "action": "pause", "message": "Spotify paused."}

    async def resume(self) -> Dict[str, Any]:
        await self._request("PUT", "/me/player/play")
        return {"status": "success", "action": "resume", "message": "Spotify resumed."}

    async def next_track(self) -> Dict[str, Any]:
        await self._request("POST", "/me/player/next")
        return {"status": "success", "action": "next", "message": "Skipped to the next track."}

    async def previous_track(self) -> Dict[str, Any]:
        await self._request("POST", "/me/player/previous")
        return {"status": "success", "action": "previous", "message": "Went back to the previous track."}

    # -------------------------------------------------------------------------
    # Now playing, like, queue
    # -------------------------------------------------------------------------

    async def currently_playing(self) -> Optional[Dict[str, Any]]:
        """Returns the currently playing track, or None when nothing is playing."""
        data = await self._request("GET", "/me/player/currently-playing")
        item = data.get("item") if isinstance(data, dict) else None
        if not item:
            return None
        artists = ", ".join(
            str(a.get("name") or "") for a in (item.get("artists") or []) if a.get("name")
        )
        return {
            "id": item.get("id"),
            "name": item.get("name") or "",
            "artist": artists,
            "album": str((item.get("album") or {}).get("name") or ""),
            "uri": item.get("uri") or "",
            "url": str((item.get("external_urls") or {}).get("spotify") or ""),
            "is_playing": bool(data.get("is_playing")),
            "progress_ms": data.get("progress_ms"),
        }

    async def like_current(self) -> Dict[str, Any]:
        """Saves the currently playing Spotify track to the user's Liked Songs."""
        current = await self.currently_playing()
        if not current or not current.get("id"):
            raise SpotifyAPIError(404, "Nothing is playing on Spotify right now, so there is no song to like.")
        await self._request("PUT", "/me/tracks", params={"ids": current["id"]})
        return {
            "status": "success",
            "action": "like",
            "track": current["name"],
            "artist": current.get("artist", ""),
            "url": current.get("url", ""),
            "message": f"Liked '{current['name']}' by {current.get('artist', '')} on Spotify.",
            "uri": current.get("uri", ""),
            "id": current.get("id", ""),
        }

    async def queue_track(
        self,
        query: Optional[str] = None,
        artist: Optional[str] = None,
        device: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Queues a searched song, or the current song when no query is given."""
        if query:
            results = await self.search_tracks(query, artist)
            if not results:
                raise SpotifyAPIError(404, f"Spotify could not find a song matching '{query}'.")
            track = results[0]
        else:
            current = await self.currently_playing()
            if not current:
                raise SpotifyAPIError(404, "Nothing is playing or queued, and no song was named.")
            track = current

        target = await self.ensure_device(device)
        await self._request(
            "POST",
            "/me/player/queue",
            params={"uri": track["uri"], "device_id": target["id"]},
        )
        return {
            "status": "success",
            "action": "queue",
            "track": track["name"],
            "artist": track.get("artist", ""),
            "uri": track["uri"],
            "device": target.get("name", ""),
            "message": f"Added '{track['name']}' by {track.get('artist', '')} to the Spotify queue.",
        }
