"""
Unit Tests for Phase 2: Media Control (MPRIS D-Bus) in Astra 2.0.
"""

import asyncio
import unittest
from unittest.mock import AsyncMock, MagicMock, PropertyMock, patch

from astra.actuators.system import SystemActuator
from astra.brain.reasoning import ReasoningEngine
from astra.desktop.manager import DesktopManager
from astra.desktop.mpris import MPRISClient


class TestMPRISClient(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.client = MPRISClient(bus_address="/nonexistent/bus/socket")

    async def test_simulation_when_bus_unavailable(self):
        """Ensures commands gracefully degrade to simulated status when D-Bus is unreachable."""
        self.assertFalse(self.client.is_available)
        players = await self.client.list_players()
        self.assertEqual(players, [])

        res_pause = await self.client.pause()
        self.assertEqual(res_pause["status"], "simulated")
        self.assertEqual(res_pause["action"], "pause")

        res_track = await self.client.get_current_track()
        self.assertEqual(res_track["status"], "simulated")

        res_vol = await self.client.set_player_volume(75)
        self.assertEqual(res_vol["status"], "simulated")
        self.assertEqual(res_vol["volume_percent"], 75)

    async def test_inspect_player_metadata_parsing(self):
        """Validates conversion of raw D-Bus xesam metadata into clean python dictionaries."""
        mock_bus = MagicMock()
        mock_bus.call = AsyncMock()

        # Mock Identity call
        mock_id_reply = MagicMock()
        mock_id_variant = MagicMock()
        mock_id_variant.value = "Spotify"
        mock_id_reply.body = [mock_id_variant]

        # Mock GetAll properties call
        mock_props_reply = MagicMock()
        status_var = MagicMock(value="Playing")
        vol_var = MagicMock(value=0.85)
        can_ctrl_var = MagicMock(value=True)

        meta_dict = {
            "xesam:title": MagicMock(value="Starboy"),
            "xesam:artist": MagicMock(value=["The Weeknd", "Daft Punk"]),
            "xesam:album": MagicMock(value="Starboy"),
            "mpris:artUrl": MagicMock(value="https://i.scdn.co/image/abc"),
            "mpris:length": MagicMock(value=230000000),  # 230 seconds
        }
        meta_var = MagicMock(value=meta_dict)

        raw_props = {
            "PlaybackStatus": status_var,
            "Volume": vol_var,
            "CanControl": can_ctrl_var,
            "CanPlay": MagicMock(value=True),
            "CanPause": MagicMock(value=True),
            "CanGoNext": MagicMock(value=True),
            "CanGoPrevious": MagicMock(value=True),
            "Metadata": meta_var,
        }
        mock_props_reply.body = [raw_props]

        # First call is Identity, second is GetAll
        mock_bus.call.side_effect = [mock_id_reply, mock_props_reply]

        info = await self.client._inspect_player(mock_bus, "org.mpris.MediaPlayer2.spotify")
        self.assertIsNotNone(info)
        self.assertEqual(info["identity"], "Spotify")
        self.assertEqual(info["playback_status"], "Playing")
        self.assertEqual(info["title"], "Starboy")
        self.assertEqual(info["artist"], "The Weeknd, Daft Punk")
        self.assertEqual(info["album"], "Starboy")
        self.assertEqual(info["length_seconds"], 230.0)
        self.assertEqual(info["volume_percent"], 85)
        self.assertTrue(info["can_go_next"])

    async def test_resolve_target_bus_prioritizes_playing(self):
        """Validates that player resolution prefers an actively playing player over paused ones."""
        mock_bus = MagicMock()
        mock_bus.call = AsyncMock()

        # 1. ListNames returns spotify and firefox
        list_reply = MagicMock()
        list_reply.body = [["org.mpris.MediaPlayer2.spotify", "org.mpris.MediaPlayer2.firefox"]]

        # 2. Spotify PlaybackStatus -> Paused
        sp_reply = MagicMock()
        sp_reply.body = [MagicMock(value="Paused")]

        # 3. Firefox PlaybackStatus -> Playing
        ff_reply = MagicMock()
        ff_reply.body = [MagicMock(value="Playing")]

        mock_bus.call.side_effect = [list_reply, sp_reply, ff_reply]

        chosen = await self.client._resolve_target_bus(mock_bus, target=None)
        self.assertEqual(chosen, "org.mpris.MediaPlayer2.firefox")

    async def test_resolve_target_bus_by_name(self):
        """Validates matching specific requested player by name."""
        mock_bus = MagicMock()
        mock_bus.call = AsyncMock()

        list_reply = MagicMock()
        list_reply.body = [["org.mpris.MediaPlayer2.spotify", "org.mpris.MediaPlayer2.zen"]]
        mock_bus.call.return_value = list_reply

        chosen = await self.client._resolve_target_bus(mock_bus, target="spotify")
        self.assertEqual(chosen, "org.mpris.MediaPlayer2.spotify")

    async def test_player_controls_call_dbus(self):
        """Verifies play, pause, next, previous methods format and dispatch correct messages."""
        with patch.object(self.client, "_get_bus", new_callable=AsyncMock) as mock_get_bus, \
             patch.object(self.client, "_resolve_target_bus", new_callable=AsyncMock) as mock_res, \
             patch.object(self.client, "_inspect_player", new_callable=AsyncMock) as mock_insp:

            mock_bus = MagicMock()
            mock_bus.call = AsyncMock()
            mock_bus.disconnect = MagicMock()
            mock_get_bus.return_value = mock_bus

            mock_res.return_value = "org.mpris.MediaPlayer2.spotify"
            mock_insp.return_value = {
                "identity": "Spotify",
                "playback_status": "Paused",
                "title": "Song Title",
            }

            with patch.object(MPRISClient, "is_available", new_callable=PropertyMock, return_value=True):
                res = await self.client.pause()
                self.assertEqual(res["status"], "success")
                self.assertEqual(res["action"], "pause")
                self.assertEqual(res["player"], "Spotify")

                res_next = await self.client.next()
                self.assertEqual(res_next["status"], "success")
                self.assertEqual(res_next["action"], "next")


class TestSystemActuatorMedia(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.mock_mpris = MagicMock(spec=MPRISClient)
        self.actuator = SystemActuator(mpris=self.mock_mpris)

    async def test_actuator_media_pause(self):
        self.mock_mpris.pause = AsyncMock(return_value={"status": "success", "action": "pause", "player": "Spotify"})
        res = await self.actuator.execute(
            "linux_media_control",
            {"subsystem": "media", "action": "pause", "player": "spotify"},
        )
        self.assertEqual(res["status"], "success")
        self.mock_mpris.pause.assert_called_with(target="spotify")

    async def test_actuator_media_status(self):
        self.mock_mpris.get_current_track = AsyncMock(
            return_value={
                "status": "success",
                "action": "status",
                "player": "Zen Browser",
                "title": "Home - NetMirror",
                "playback_status": "Playing",
            }
        )
        res = await self.actuator.execute(
            "linux_media_control",
            {"subsystem": "media", "action": "status"},
        )
        self.assertEqual(res["status"], "success")
        self.assertEqual(res["title"], "Home - NetMirror")
        self.mock_mpris.get_current_track.assert_called_with(target=None)

    async def test_actuator_media_volume(self):
        self.mock_mpris.set_player_volume = AsyncMock(
            return_value={"status": "success", "action": "set_volume", "volume_percent": 65}
        )
        res = await self.actuator.execute(
            "linux_media_control",
            {"subsystem": "media", "action": "volume", "value": "65%"},
        )
        self.assertEqual(res["status"], "success")
        self.mock_mpris.set_player_volume.assert_called_with(65, target=None)

    async def test_actuator_list_players(self):
        self.mock_mpris.list_players = AsyncMock(
            return_value=[
                {"identity": "Spotify", "playback_status": "Paused"},
                {"identity": "Zen Browser", "playback_status": "Playing"},
            ]
        )
        res = await self.actuator.execute(
            "linux_media_control",
            {"subsystem": "media", "action": "list_players"},
        )
        self.assertEqual(res["status"], "success")
        self.assertEqual(res["count"], 2)
        self.assertIn("Spotify", res["summary"])


class TestReasoningMediaSelection(unittest.TestCase):
    def setUp(self):
        self.engine = ReasoningEngine(llm_provider=MagicMock(), security_gateway=MagicMock())

    def test_media_tool_selection_queries(self):
        queries = [
            "what song is playing right now?",
            "pause spotify",
            "resume music",
            "skip to next track",
            "who is singing?",
            "what is the current playback status?",
        ]
        for q in queries:
            tools = self.engine.select_tools_for_turn(q)
            self.assertIsNotNone(tools, f"Failed selecting tools for query: {q}")
            tool_names = [t["function"]["name"] for t in tools]
            self.assertIn("linux_media_control", tool_names, f"linux_media_control not found for: {q}")
