"""Tests for textual tool-call parsing, argument repair, and markup stripping."""

from __future__ import annotations

import json
import unittest
from unittest import mock

from astra.brain.providers.base import LLMResponse, ToolCall
from astra.brain.reasoning import ReasoningEngine
from astra.brain.tool_calls import (
    extract_song_request,
    parse_textual_tool_calls,
    repair_tool_arguments,
    strip_tool_markup,
)
from astra.brain.providers.openai_provider import OpenAIProvider


class TextualToolCallTests(unittest.TestCase):
    def test_parses_qwen_style_tool_call(self):
        content = (
            "<tool_call>\n<function=spotify_control>\n"
            "<parameter=action>play</parameter>\n"
            "<parameter=query>Falling Apart</parameter>\n"
            "<parameter=artist>Karan Aujla</parameter>\n"
            "</function>\n</tool_call>"
        )
        calls = parse_textual_tool_calls(content, allowed_names={"spotify_control"})
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0].name, "spotify_control")
        self.assertEqual(calls[0].arguments["query"], "Falling Apart")
        self.assertEqual(calls[0].arguments["artist"], "Karan Aujla")

    def test_ignores_disallowed_names_and_plain_text(self):
        content = "<tool_call><function=terminal_execute><parameter=command>rm -rf /</parameter></function></tool_call>"
        self.assertEqual(parse_textual_tool_calls(content, allowed_names={"spotify_control"}), [])
        self.assertEqual(parse_textual_tool_calls("Just a normal answer."), [])

    def test_strips_markup_from_answer(self):
        content = (
            "Sure. <tool_call><function=spotify_control><parameter=action>play</parameter>"
            "</function></tool_call> Enjoy the song."
        )
        self.assertEqual(strip_tool_markup(content), "Sure. Enjoy the song.")
        self.assertEqual(strip_tool_markup("plain answer"), "plain answer")

    def test_extracts_song_and_artist(self):
        self.assertEqual(
            extract_song_request("play falling apart by karan aujla"),
            ("falling apart", "karan aujla"),
        )
        self.assertEqual(extract_song_request("play music"), (None, None))
        self.assertEqual(
            extract_song_request("queue falling apart by karan aujla on spotify"),
            ("falling apart", "karan aujla"),
        )


class ArgumentRepairTests(unittest.TestCase):
    def test_song_stuffed_into_action_is_repaired_from_user_request(self):
        repaired = repair_tool_arguments(
            "spotify_control",
            {"action": "play, Karan Aujla, Falling Apart.", "query": None, "artist": None},
            "play falling apart by karan aujla",
        )
        self.assertEqual(repaired["action"], "play")
        self.assertEqual(repaired["query"], "falling apart")
        self.assertEqual(repaired["artist"], "karan aujla")

    def test_missing_song_is_filled_from_user_request(self):
        repaired = repair_tool_arguments(
            "spotify_control",
            {"action": "play"},
            "play Falling Apart by Karan Aujla on Spotify",
        )
        self.assertEqual(repaired["action"], "play")
        self.assertEqual(repaired["query"], "Falling Apart")
        self.assertEqual(repaired["artist"], "Karan Aujla")

    def test_like_action_is_kept_without_song(self):
        repaired = repair_tool_arguments(
            "spotify_control", {"action": "like", "query": None}, "like this song"
        )
        self.assertEqual(repaired["action"], "like")
        self.assertNotIn("query", repaired)

    def test_openai_stream_tool_fragments_are_assembled(self):
        partial = {
            0: {"id": "call_1", "name": "spotify_control", "arguments": '{"action": "play"'},
        }
        partial[0]["arguments"] += ', "query": "Falling Apart"}'
        calls = OpenAIProvider._finish_partial_tools(partial)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0].name, "spotify_control")
        self.assertEqual(calls[0].arguments["query"], "Falling Apart")


class ReasoningTextualCallTests(unittest.IsolatedAsyncioTestCase):
    async def test_textual_tool_call_is_executed_not_printed(self):
        provider = mock.Mock()
        provider.name = "mock"

        async def fake_stream(messages, tools=None, temperature=0.7):
            yield mock.Mock(
                delta_content=(
                    "<tool_call><function=spotify_control><parameter=action>play</parameter>"
                    "<parameter=query>Falling Apart</parameter>"
                    "<parameter=artist>Karan Aujla</parameter></function></tool_call>"
                ),
                tool_calls=[],
                is_final=True,
                finish_reason="stop",
            )

        provider.stream_response = fake_stream
        gateway = mock.Mock()

        async def approve(tool_name, arguments):
            return True, "ok"

        gateway.evaluate_and_authorize = approve
        engine = ReasoningEngine(provider, gateway)
        captured = {}

        async def executor(tool_name, arguments):
            captured.update(arguments)
            return {"status": "success", "message": "Playing Falling Apart."}

        engine.register_tool_executor("spotify_control", executor)

        events = []
        async for event in engine.stream_turn("play falling apart by karan aujla"):
            events.append(event)

        done = [e for e in events if e.get("type") == "done"]
        self.assertTrue(done)
        self.assertEqual(captured["query"], "Falling Apart")
        self.assertEqual(captured["artist"], "Karan Aujla")
        self.assertEqual(done[-1]["content"], "Playing Falling Apart.")
        self.assertEqual(done[-1]["tool_calls_executed"][0]["tool"], "spotify_control")

        streamed_text = "".join(
            e.get("delta", "") for e in events if e.get("type") == "token"
        )
        self.assertNotIn("<tool_call", streamed_text)

    async def test_execute_turn_recovers_textual_call(self):
        provider = mock.Mock()
        provider.name = "mock"
        provider.generate_response = mock.AsyncMock(
            return_value=LLMResponse(
                content=(
                    "<tool_call><function=spotify_control><parameter=action>like</parameter>"
                    "</function></tool_call>"
                ),
                tool_calls=[],
                finish_reason="stop",
            )
        )
        gateway = mock.Mock()

        async def approve(tool_name, arguments):
            return True, "ok"

        gateway.evaluate_and_authorize = approve
        engine = ReasoningEngine(provider, gateway)
        captured = {}

        async def executor(tool_name, arguments):
            captured.update(arguments)
            return {"status": "success", "message": "Liked the song."}

        engine.register_tool_executor("spotify_control", executor)
        result = await engine.execute_turn("like this song", max_steps=2)
        self.assertEqual(captured["action"], "like")
        self.assertEqual(result["content"], "Liked the song.")


if __name__ == "__main__":
    unittest.main()
