"""
Automated Unit Tests for Astra 2.0 Voice Pipeline and Piper Neural TTS.
"""

import asyncio
import os
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from astra.events.bus import AsyncEventBus
from astra.events.events import VoiceInputReceived, VoiceStateChanged
from astra.voice.pipeline import VoicePipeline, pcm_to_wav
from astra.voice.text_cleaner import clean_dictation, clean_for_speech
from astra.voice.tts import PiperTTS, create_minimal_wav


class FakeCapture:
    """Capture stand-in: exercises gates/flush without touching a device."""

    def __init__(self, pcm: bytes = b"\x00" * 3200) -> None:
        self.pcm = pcm
        self.mode = "off"
        self.is_running = False
        self.started = 0
        self.flushed = 0
        self.config: dict = {}

    async def start(self) -> bool:
        self.started += 1
        self.is_running = True
        return True

    async def stop(self) -> None:
        self.is_running = False

    def set_mode(self, mode: str) -> None:
        self.mode = mode

    def open_gate(self, mode: str = "ptt") -> None:
        self.mode = mode

    def close_gate(self) -> None:
        self.mode = "off"

    def configure(self, **kwargs) -> None:
        self.config.update(kwargs)

    def flush_utterance(self) -> bytes:
        self.flushed += 1
        return self.pcm


class TestVoicePipeline(unittest.IsolatedAsyncioTestCase):
    """Verifies speech normalization, Piper TTS disk caching, PTT hotkeys, and barge-in."""

    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp.name)
        self.bus = AsyncEventBus(max_queue_size=50)

        self.mock_stt = MagicMock()
        self.mock_stt.transcribe.return_value = "Run pytest suite"

        self.tts = PiperTTS(
            voice_model="en_US-lessac-medium",
            cache_dir=self.tmp_path / "tts_cache",
        )
        self.capture = FakeCapture()
        self.pipeline = VoicePipeline(
            event_bus=self.bus,
            stt_engine=self.mock_stt,
            tts_engine=self.tts,
            capture=self.capture,
        )
        self.pipeline.hold_to_open_delay = 0.0

    async def asyncTearDown(self):
        self.tmp.cleanup()

    def test_text_normalization_for_speech(self):
        """Verifies stripping code blocks, markdown symbols, and raw URLs."""
        raw_markdown = (
            "Here is the code:\n"
            "```python\n"
            "def foo():\n"
            "    return 42\n"
            "```\n"
            "Please check `config.py` and visit https://github.com/astral/astra.\n"
            "◈ Bullet item 1 [Documentation](https://docs.astra.ai)"
        )
        cleaned = clean_for_speech(raw_markdown)

        # Code block should be summarized
        self.assertIn("Code block omitted.", cleaned)
        self.assertNotIn("def foo():", cleaned)

        # Backticks stripped
        self.assertIn("config.py", cleaned)
        self.assertNotIn("`", cleaned)

        # URLs replaced with "link"
        self.assertNotIn("https://github.com/astral/astra", cleaned)
        self.assertIn("link", cleaned)

        # Decorative symbols stripped
        self.assertNotIn("◈", cleaned)
        self.assertIn("Documentation", cleaned)

    async def test_tts_disk_caching(self):
        """Verifies deterministic audio file caching based on voice model and text hash."""
        text = "Task completed successfully."
        cache_path = self.tts.get_cache_path(text)

        self.assertFalse(cache_path.exists())
        generated_path = await self.tts.synthesize(text)

        self.assertTrue(generated_path.exists())
        self.assertEqual(generated_path, cache_path)
        self.assertGreater(generated_path.stat().st_size, 44)

        # Second call should immediately hit disk cache
        mtime_first = generated_path.stat().st_mtime
        second_path = await self.tts.synthesize(text)
        self.assertEqual(second_path, generated_path)
        self.assertEqual(second_path.stat().st_mtime, mtime_first)

    async def test_instant_barge_in_interruption(self):
        """Verifies that starting microphone input or explicit interrupt kills active audio playback."""
        mock_proc = MagicMock()
        mock_proc.poll.return_value = None  # Process is running
        mock_proc.pid = 9999

        self.tts._current_player_process = mock_proc
        self.pipeline.state = "SPEAKING"

        # Depressing Push-to-Talk (Right Ctrl) triggers instant barge-in
        res = await self.pipeline.handle_hotkey("Control_R", "down")

        self.assertEqual(res["status"], "recording_started")
        self.assertEqual(self.pipeline.state, "LISTENING")
        mock_proc.terminate.assert_called_once()
        mock_proc.kill.assert_called_once()
        self.assertIsNone(self.tts._current_player_process)

    async def test_transcribe_audio_publishes_event(self):
        """Verifies in-memory transcription flow and VoiceInputReceived event emission."""
        # Create minimal dummy audio bytes
        dummy_wav = self.tmp_path / "dummy.wav"
        create_minimal_wav(dummy_wav, 0.2)
        raw_audio = dummy_wav.read_bytes()

        res = await self.pipeline.transcribe_audio(raw_audio)

        self.assertEqual(res["status"], "success")
        self.assertEqual(res["transcript"], "Run pytest suite")
        self.assertGreaterEqual(res["duration_ms"], 0.0)

        history = self.bus.get_history()
        received_events = [e for e in history if isinstance(e, VoiceInputReceived)]
        self.assertEqual(len(received_events), 1)
        self.assertEqual(received_events[0].transcript, "Run pytest suite")

    def test_pcm_to_wav_swaps_big_endian_capture(self):
        """pw-record streams big-endian frames; WAV must hold little-endian."""
        samples = [1000, -1000] * 8
        be_pcm = struct.pack(">" + "h" * len(samples), *samples)
        wav = pcm_to_wav(be_pcm, 16000, big_endian=True)
        self.assertTrue(wav.startswith(b"RIFF"))
        self.assertEqual(len(wav), 44 + len(be_pcm))
        decoded = struct.unpack("<" + "h" * len(samples), wav[44:])
        self.assertEqual(list(decoded), samples)

    def test_pcm_to_wav_keeps_native_order(self):
        samples = [1000, -1000] * 8
        le_pcm = struct.pack("<" + "h" * len(samples), *samples)
        wav = pcm_to_wav(le_pcm, 16000, big_endian=False)
        self.assertEqual(list(struct.unpack("<" + "h" * len(samples), wav[44:])), samples)

    def test_stt_payload_wraps_headerless_pcm(self):
        payload = self.pipeline._stt_payload(b"\x10\x00" * 1600)
        self.assertEqual(payload[:4], b"RIFF")

    def test_stt_payload_preserves_existing_container(self):
        webm = b"\x1aE\xdf\xa3" + b"0" * 100
        self.assertEqual(self.pipeline._stt_payload(webm), webm)

    async def test_transcribe_audio_wraps_raw_pcm_before_stt(self):
        seen = {}

        def fake_transcribe(data):
            seen["data"] = data
            return "hello"

        self.pipeline.stt = MagicMock()
        self.pipeline.stt.transcribe.side_effect = fake_transcribe
        # A capture engine is not a LocalWhisperSTT, so the fake is used directly.
        res = await self.pipeline.transcribe_audio(b"\x10\x00" * 1600)

        self.assertEqual(res["transcript"], "hello")
        self.assertTrue(seen["data"].startswith(b"RIFF"))

    async def test_hotkey_state_lifecycle(self):
        """Verifies state transitions from LISTENING to TRANSCRIBING on hotkey release."""
        await self.pipeline.handle_hotkey("Control_R", "down")
        self.assertEqual(self.pipeline.state, "LISTENING")

        await self.pipeline.handle_hotkey("Control_R", "up")
        self.assertEqual(self.pipeline.state, "TRANSCRIBING")

    async def test_holding_wait_and_auto_open(self):
        """Verifies that when drawer is closed, a hold delay triggers auto-opening and listening."""
        self.pipeline.hold_to_open_delay = 0.05
        self.pipeline._is_caelestia_dashboard_open = lambda: False
        opened = []
        self.pipeline._open_caelestia_dashboard = lambda: opened.append(True)

        res = await self.pipeline.handle_hotkey("Control_R", "down")
        self.assertEqual(res["status"], "holding_wait")
        self.assertEqual(self.pipeline.state, "IDLE")

        # Wait for hold delay and drawer open
        await asyncio.sleep(0.25)
        self.assertEqual(len(opened), 1)
        self.assertEqual(self.pipeline.state, "LISTENING")

        # Key release
        res_up = await self.pipeline.handle_hotkey("Control_R", "up")
        self.assertEqual(res_up["status"], "transcribing")
        self.assertEqual(self.pipeline.state, "TRANSCRIBING")

    async def test_holding_cancel_on_early_release(self):
        """Verifies that releasing Right Ctrl before the hold delay cancels without opening."""
        self.pipeline.hold_to_open_delay = 0.5
        self.pipeline._is_caelestia_dashboard_open = lambda: False
        opened = []
        self.pipeline._open_caelestia_dashboard = lambda: opened.append(True)

        res = await self.pipeline.handle_hotkey("Control_R", "down")
        self.assertEqual(res["status"], "holding_wait")

        # Early release
        res_up = await self.pipeline.handle_hotkey("Control_R", "up")
        self.assertEqual(res_up["status"], "hold_cancelled")
        self.assertEqual(self.pipeline.state, "IDLE")
        self.assertEqual(len(opened), 0)

    def test_clean_dictation_filler_words_and_corrections(self):
        """Verifies filler word removal and spoken self-corrections (Nixi style)."""
        raw = "Hey Sam, I am running about ten, actually fifteen minutes late"
        cleaned = clean_dictation(raw)
        self.assertEqual(cleaned, "Hey Sam, I am running about fifteen minutes late")

        # Test filler words
        raw_fillers = "um so uh I wanted to check if the server is up question mark"
        cleaned_fillers = clean_dictation(raw_fillers)
        self.assertEqual(cleaned_fillers, "So I wanted to check if the server is up?")

        # Test scratch that
        raw_scratch = "call Dave scratch that call Sarah"
        cleaned_scratch = clean_dictation(raw_scratch)
        self.assertEqual(cleaned_scratch, "Call Sarah")

    def test_clean_dictation_spoken_formatting_and_bullets(self):
        """Verifies converting spoken formatting into newlines and bullet points."""
        raw = "todo list new line bullet point fix tests bullet point deploy daemon"
        cleaned = clean_dictation(raw)
        self.assertIn("Todo list", cleaned)
        self.assertIn("• Fix tests", cleaned)
        self.assertIn("• Deploy daemon", cleaned)


class SlowEngine:
    """Reasoning engine stand-in whose turn can be cancelled."""

    def __init__(self, delay: float = 0.4) -> None:
        self.delay = delay

    def select_tools_for_turn(self, user_input):
        return None

    async def execute_turn(self, user_input, tools=None, **kwargs):
        await asyncio.sleep(self.delay)
        return {"content": "Stale reply that must never be spoken."}


class TestVoiceBargeIn(unittest.IsolatedAsyncioTestCase):
    """Phase 2: interruption cancels the turn and drops stale output."""

    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.bus = AsyncEventBus(max_queue_size=50)
        self.stt = MagicMock()
        self.stt.transcribe.return_value = "turn on the lights"
        self.tts = MagicMock()
        self.tts.synthesize = AsyncMock(return_value=Path(self.tmp.name) / "reply.mp3")
        self.tts.is_playing = MagicMock(return_value=False)
        self.tts.play_audio = MagicMock(return_value=None)
        self.tts.stop_playback = MagicMock(return_value=True)
        self.capture = FakeCapture()
        self.pipeline = VoicePipeline(
            event_bus=self.bus,
            stt_engine=self.stt,
            tts_engine=self.tts,
            capture=self.capture,
            enable_audio_capture=True,
        )
        self.pipeline.reasoning_engine = SlowEngine(delay=0.4)
        self.pipeline.hold_to_open_delay = 0.0

    async def asyncTearDown(self):
        self.pipeline.interrupt()
        await asyncio.sleep(0)
        self.tmp.cleanup()

    async def test_speech_start_while_speaking_cancels_turn(self):
        turn = self.pipeline._begin_turn()
        turn.task = asyncio.create_task(asyncio.sleep(5))
        self.pipeline.state = "SPEAKING"

        await self.pipeline._on_capture_speech_start()
        await asyncio.sleep(0)

        self.assertTrue(turn.cancel.is_set())
        self.assertTrue(turn.task.cancelled() or turn.task.done())
        self.assertIsNone(self.pipeline._turn)
        self.assertEqual(self.pipeline.state, "LISTENING")

    async def test_interrupt_stops_registered_streamer(self):
        streamer = MagicMock()
        self.pipeline._current_streamer = streamer
        self.pipeline.interrupt()
        streamer.stop.assert_called_once()
        self.assertIsNone(self.pipeline._current_streamer)

    async def test_stale_turn_never_speaks_after_interrupt(self):
        run = asyncio.create_task(self.pipeline._run_turn("old question"))
        await asyncio.sleep(0.05)
        self.assertEqual(self.pipeline.state, "THINKING")

        self.pipeline.interrupt()
        await asyncio.gather(run, return_exceptions=True)
        await asyncio.sleep(0.6)

        self.tts.synthesize.assert_not_called()
        self.tts.play_audio.assert_not_called()
        self.assertIsNone(self.pipeline._turn)

    async def test_new_turn_gets_new_id_and_cancels_previous(self):
        first = self.pipeline._begin_turn()
        second = self.pipeline._begin_turn()
        self.assertNotEqual(first.id, second.id)
        self.assertTrue(first.cancel.is_set())
        self.assertIs(self.pipeline._turn, second)

    async def test_full_astra_uses_continuous_capture(self):
        await self.pipeline.start_full_astra()
        self.assertEqual(self.capture.mode, "continuous")
        self.assertTrue(self.pipeline.is_full_astra_active)

        await self.pipeline.stop_full_astra()
        self.assertEqual(self.capture.mode, "off")
        self.assertFalse(self.pipeline.is_full_astra_active)

    async def test_full_astra_utterance_dispatches_one_turn(self):
        self.pipeline.reasoning_engine = SlowEngine(delay=0.0)
        await self.pipeline.start_full_astra()
        self.pipeline._transcribe_segment = AsyncMock(return_value="astra open files")

        await self.pipeline._on_capture_utterance(b"\x00" * 3200, "full_astra")
        await asyncio.sleep(0.05)

        self.assertEqual(self.pipeline._latest_query, "open files")

    async def test_ptt_flush_transcribes_captured_audio(self):
        self.pipeline.reasoning_engine = SlowEngine(delay=0.0)
        self.pipeline.transcribe_audio = AsyncMock(
            return_value={"status": "success", "transcript": "hello there"}
        )
        await self.pipeline.handle_hotkey("F12", "down")
        await self.pipeline.handle_hotkey("F12", "up")
        self.assertEqual(self.capture.flushed, 1)

        await self.pipeline._on_capture_utterance(b"\x00" * 3200, "ptt")
        await asyncio.sleep(0.05)
        self.pipeline.transcribe_audio.assert_awaited_once()
        self.assertEqual(self.pipeline._latest_query, "hello there")


if __name__ == "__main__":
    unittest.main()
