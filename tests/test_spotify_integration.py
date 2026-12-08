"""Tests for Spotify playback control (auth, Web API client, and actuator)."""

from __future__ import annotations

import asyncio
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from astra.actuators.spotify import SpotifyActuator
from astra.config.settings import SpotifySettings
from astra.integrations.spotify.auth import SpotifyAuth
from astra.integrations.spotify.client import SpotifyAPIError, SpotifyClient


class FakeAuth:
    def __init__(self, token="token-123", linked=True):
        self.token = token
        self.linked = linked
        self.client_id = "client-id"
        self.refreshed = 0

    def is_authenticated(self):
        return self.linked

    async def get_access_token(self, force_refresh=False):
        if force_refresh:
            self.refreshed += 1
        return self.token


class FakeMPRIS:
    def __init__(self):
        self.calls = []

    async def get_current_track(self, target=None):
        self.calls.append(("current", target))
        return {
            "status": "success",
            "title": "Falling Apart",
            "artist": "Karan Aujla",
            "album": "Single",
            "playback_status": "Playing",
        }

    async def pause(self, target=None):
        self.calls.append(("pause", target))
        return {"status": "success", "action": "pause"}

    async def play(self, target=None):
        self.calls.append(("play", target))
        return {"status": "success", "action": "play"}

    async def next(self, target=None):
        return {"status": "success", "action": "next"}

    async def previous(self, target=None):
        return {"status": "success", "action": "previous"}

    async def stop(self, target=None):
        return {"status": "success", "action": "stop"}


class FakeSpotifyClient(SpotifyClient):
    """Records API calls and returns canned Spotify responses."""

    def __init__(self, auth=None):
        super().__init__(auth=auth or FakeAuth())
        self.calls = []

    async def _request(self, method, path, params=None, payload=None):
        self.calls.append((method, path, params, payload))
        if path == "/search":
            return {
                "tracks": {
                    "items": [
                        {
                            "id": "trk1",
                            "name": "Falling Apart",
                            "artists": [{"name": "Karan Aujla"}],
                            "album": {"name": "Single"},
                            "uri": "spotify:track:trk1",
                            "external_urls": {"spotify": "https://open.spotify.com/track/trk1"},
                        }
                    ]
                }
            }
        if path == "/me/player/devices":
            return {"devices": [{"id": "dev1", "name": "Desktop", "is_active": True}]}
        if path == "/me/player/currently-playing":
            return {
                "is_playing": True,
                "item": {
                    "id": "cur1",
                    "name": "Current Song",
                    "artists": [{"name": "Artist"}],
                    "album": {"name": "Album"},
                    "uri": "spotify:track:cur1",
                    "external_urls": {"spotify": "https://open.spotify.com/track/cur1"},
                },
            }
        return {}


class SpotifyAuthTests(unittest.TestCase):
    def test_pkce_pair_and_authorization_url(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = SpotifySettings(
                client_id="cid-123", token_path=str(Path(tmp) / "token.json")
            )
            auth = SpotifyAuth(settings=settings)
            verifier, challenge = auth._pkce_pair()
            self.assertGreaterEqual(len(verifier), 43)
            self.assertNotIn("=", challenge)

            url = auth.build_authorization_url(verifier, challenge, "state-1")
            self.assertIn("client_id=cid-123", url)
            self.assertIn("code_challenge_method=S256", url)
            self.assertIn("redirect_uri=", url)
            self.assertIn("state=state-1", url)

            auth.save_tokens({"refresh_token": "r", "access_token": "a", "expires_at": 0})
            self.assertTrue(auth.is_authenticated())
            self.assertEqual(Path(settings.token_path).stat().st_mode & 0o077, 0)
            auth.logout()
            self.assertFalse(auth.is_authenticated())


class SpotifyClientTests(unittest.IsolatedAsyncioTestCase):
    async def test_play_track_searches_and_starts_exact_uri(self):
        client = FakeSpotifyClient()
        result = await client.play_track("Falling Apart", artist="Karan Aujla")

        self.assertEqual(result["status"], "success")
        self.assertEqual(result["uri"], "spotify:track:trk1")
        search_call = next(c for c in client.calls if c[1] == "/search")
        self.assertIn("Falling Apart", search_call[2]["q"])
        self.assertIn("Karan Aujla", search_call[2]["q"])

        play_call = next(c for c in client.calls if c[1] == "/me/player/play")
        self.assertEqual(play_call[0], "PUT")
        self.assertEqual(play_call[3]["uris"], ["spotify:track:trk1"])
        self.assertEqual(play_call[2]["device_id"], "dev1")

    async def test_transport_and_like_and_queue(self):
        client = FakeSpotifyClient()
        await client.pause()
        await client.resume()
        await client.next_track()
        await client.previous_track()
        liked = await client.like_current()
        queued = await client.queue_track()

        paths = [c[1] for c in client.calls]
        self.assertIn("/me/player/pause", paths)
        self.assertIn("/me/player/play", paths)
        self.assertIn("/me/player/next", paths)
        self.assertIn("/me/player/previous", paths)
        self.assertEqual(liked["track"], "Current Song")
        self.assertEqual(queued["track"], "Current Song")

        like_call = next(c for c in client.calls if c[1] == "/me/tracks")
        self.assertEqual(like_call[2]["ids"], "cur1")
        queue_call = next(c for c in client.calls if c[1] == "/me/player/queue")
        self.assertEqual(queue_call[2]["uri"], "spotify:track:cur1")

    async def test_unlinked_requests_fail_with_login_hint(self):
        client = SpotifyClient(auth=FakeAuth(token=None, linked=False))
        with self.assertRaises(SpotifyAPIError) as ctx:
            await client.play_track("Falling Apart")
        self.assertIn("astra spotify login", str(ctx.exception))


class SpotifyActuatorTests(unittest.IsolatedAsyncioTestCase):
    async def test_play_without_link_opens_spotify_search(self):
        auth = FakeAuth(linked=False)
        actuator = SpotifyActuator(auth=auth, client=FakeSpotifyClient(auth=auth), mpris=FakeMPRIS())

        opened = {}
        with mock.patch.object(SpotifyActuator, "_launch_spotify", return_value=None), mock.patch.object(
            SpotifyActuator,
            "_open_uri",
            side_effect=lambda uri: opened.setdefault("uri", uri) or True,
        ):
            result = await actuator.execute(
                "spotify_control",
                {"action": "play", "query": "Falling Apart", "artist": "Karan Aujla"},
            )

        self.assertEqual(result["status"], "search_opened")
        self.assertTrue(opened["uri"].startswith("spotify:search:"))
        self.assertIn("astra spotify login", result["message"])

    async def test_like_without_link_uses_spotify_shortcut(self):
        auth = FakeAuth(linked=False)
        actuator = SpotifyActuator(auth=auth, client=FakeSpotifyClient(auth=auth), mpris=FakeMPRIS())
        with mock.patch.object(SpotifyActuator, "_focus_spotify", return_value=True), mock.patch.object(
            SpotifyActuator, "_press_like_shortcut", return_value=True
        ):
            result = await actuator.execute("spotify_control", {"action": "like"})
        self.assertEqual(result["status"], "shortcut_sent")
        self.assertIn("Alt+Shift+B", result["message"])

    async def test_queue_without_link_asks_for_login(self):
        auth = FakeAuth(linked=False)
        actuator = SpotifyActuator(auth=auth, client=FakeSpotifyClient(auth=auth), mpris=FakeMPRIS())
        result = await actuator.execute("spotify_control", {"action": "queue", "query": "Song"})
        self.assertEqual(result["status"], "auth_required")
        self.assertIn("astra spotify login", result["message"])

    async def test_transport_and_current_use_mpris(self):
        auth = FakeAuth(linked=False)
        mpris = FakeMPRIS()
        actuator = SpotifyActuator(auth=auth, client=FakeSpotifyClient(auth=auth), mpris=mpris)

        pause = await actuator.execute("spotify_control", {"action": "pause"})
        current = await actuator.execute("spotify_control", {"action": "current"})

        self.assertEqual(pause["status"], "success")
        self.assertEqual(current["action"], "current")
        self.assertEqual(current["title"], "Falling Apart")
