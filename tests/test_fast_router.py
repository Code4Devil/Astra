"""Tests for the deterministic voice fast router."""

import unittest

from astra.voice.fast_router import fast_reply, route_fast_command


class TestFastRouter(unittest.TestCase):

    def test_play_song_by_artist(self):
        self.assertEqual(
            route_fast_command("play falling apart by karan aujla"),
            ("spotify_control", {"action": "play", "query": "falling apart", "artist": "karan aujla"}),
        )

    def test_play_song_without_artist(self):
        self.assertEqual(
            route_fast_command("Play Despacito."),
            ("spotify_control", {"action": "play", "query": "Despacito", "artist": ""}),
        )

    def test_transport_controls(self):
        self.assertEqual(route_fast_command("pause the music")[1], {"action": "pause"})
        self.assertEqual(route_fast_command("next song")[1], {"action": "next"})
        self.assertEqual(route_fast_command("resume")[1], {"action": "resume"})
        self.assertEqual(route_fast_command("what's playing")[1], {"action": "current"})
        self.assertEqual(route_fast_command("like this song")[1], {"action": "like"})

    def test_open_known_app(self):
        self.assertEqual(
            route_fast_command("open spotify"),
            ("app_launch", {"app_name": "spotify"}),
        )

    def test_complex_requests_fall_through(self):
        self.assertIsNone(route_fast_command("open my project in cursor and run the tests"))
        self.assertIsNone(route_fast_command("play"))
        self.assertIsNone(route_fast_command("summarize my emails"))

    def test_fast_reply_prefers_tool_message(self):
        self.assertEqual(
            fast_reply("spotify_control", {"action": "pause"}, {"message": "Spotify paused."}),
            "Spotify paused.",
        )
        self.assertEqual(
            fast_reply("spotify_control", {"action": "play", "query": "Falling Apart", "artist": "Karan Aujla"}, {}),
            "Playing Falling Apart. by Karan Aujla.",
        )


if __name__ == "__main__":
    unittest.main()
