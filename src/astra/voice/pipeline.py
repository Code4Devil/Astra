"""
Voice Pipeline Coordinator for Astra 2.0.

Orchestrates Speech-to-Text (faster-whisper), Text-to-Speech (Piper),
push-to-talk hotkey gating, event publishing, and instant barge-in audio interruption.
"""

from __future__ import annotations

import array
import asyncio
import json
import logging
import os
import sys
from pathlib import Path
import re
import shutil
import signal
import struct
import subprocess
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from astra.events.bus import AsyncEventBus
from astra.events.events import CompanionVoiceEvent, VoiceInputReceived, VoiceStateChanged
from astra.perception.voice import LocalWhisperSTT, VoicePerception
from astra.voice.text_cleaner import clean_dictation
from astra.voice.capture import AudioCapture, CaptureConfig
from astra.voice.tts import PiperTTS

logger = logging.getLogger(__name__)


# Container signatures STT can already decode; anything else is treated as raw
# capture PCM and wrapped in WAV before transcription.
_AUDIO_CONTAINER_MAGIC = (
    b"RIFF",  # WAV
    b"OggS",  # Ogg
    b"ID3",  # MP3 with an ID3 tag
    b"\xff\xfb",  # MP3 frame
    b"\x1aE\xdf\xa3",  # WebM/Matroska
    b"fLaC",  # FLAC
)


def looks_like_audio_container(data: bytes) -> bool:
    """True when the payload already carries a container STT can decode."""
    return bool(data) and data.startswith(_AUDIO_CONTAINER_MAGIC)


def pcm_to_wav(pcm: bytes, sample_rate: int = 16000, big_endian: bool = True) -> bytes:
    """
    Wraps header-less capture PCM in a WAV container for STT.

    ``pw-record`` streams big-endian (Sun/NeXT) frames while WAV is
    little-endian, so samples are byte-swapped when the capture order differs
    from the host's native order.
    """
    samples = len(pcm) // 2
    data = pcm[: samples * 2]
    if samples and big_endian != (sys.byteorder == "big"):
        buf = array.array("h")
        buf.frombytes(data)
        buf.byteswap()
        data = buf.tobytes()
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        len(data) + 36,
        b"WAVE",
        b"fmt ",
        16,
        1,  # PCM
        1,  # mono
        sample_rate,
        sample_rate * 2,
        2,
        16,
        b"data",
        len(data),
    )
    return header + data


def fix_wav_header(raw_bytes: bytes) -> bytes:
    """
    Wraps raw PCM audio bytes (from active recording subprocess) into a valid 44-byte WAV container.
    Fixes the 'fmt chunk and/or data chunk missing' error when reading incomplete WAV files
    during live streaming transcription.
    """
    if len(raw_bytes) <= 44:
        return b""
    pcm_data = raw_bytes[44:]
    pcm_len = len(pcm_data)
    # 44-byte standard RIFF WAVE header for 16kHz 16-bit mono PCM:
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        pcm_len + 36,
        b"WAVE",
        b"fmt ",
        16,
        1,       # PCM format
        1,       # mono
        16000,   # 16kHz
        32000,   # byte rate: 16000 * 1 * 2
        2,       # block align
        16,      # 16-bit
        b"data",
        pcm_len,
    )
    return header + pcm_data


@dataclass
class VoiceTurn:
    """Owns one spoken request/response and its cancellation state."""

    id: str
    cancel: asyncio.Event = field(default_factory=asyncio.Event)
    task: Optional[asyncio.Task] = None
    created_at: float = field(default_factory=time.time)


class SentenceTTSStreamer:
    """
    Pipelined sentence-by-sentence neural TTS streaming.
    Synthesizes and queues audio for Sentence 1 as soon as Sentence 1 punctuation arrives,
    playing it over PipeWire while subsequent sentences are still streaming from the LLM.
    """

    def __init__(self, tts: PiperTTS):
        self.tts = tts
        self._queue: asyncio.Queue[Optional[str]] = asyncio.Queue()
        self._buffer: str = ""
        self._worker_task: Optional[asyncio.Task] = None
        self._is_stopped: bool = False

    async def start(self) -> None:
        self._is_stopped = False
        self._worker_task = asyncio.create_task(self._playback_loop())

    async def push_chunk(self, delta: str) -> None:
        """Pushes a token delta. If a sentence boundary or natural clause is found, enqueues the chunk."""
        if self._is_stopped:
            return
        self._buffer += delta
        words = self._buffer.strip().split()
        # Look for sentence boundaries (. ! ? \n) OR clause boundaries (, ; : —) if at least 4 words
        match = re.search(r"([.!?\n]+(?:\s+|$))", self._buffer)
        if not match and len(words) >= 4:
            match = re.search(r"([,;:—]+(?:\s+))", self._buffer)

        if match:
            end_idx = match.end()
            sentence = self._buffer[:end_idx].strip()
            self._buffer = self._buffer[end_idx:]
            if sentence and len(sentence.split()) >= 1:
                await self._queue.put(sentence)

    async def finish(self) -> None:
        """Flushes any remaining text in buffer and waits for playback queue to finish."""
        if self._is_stopped:
            return
        rem = self._buffer.strip()
        self._buffer = ""
        if rem and len(rem.split()) >= 1:
            await self._queue.put(rem)
        await self._queue.put(None)  # Sentinel to terminate queue
        if self._worker_task:
            try:
                await self._worker_task
            except Exception:
                pass

    def stop(self) -> None:
        """Instant interrupt / cancellation."""
        self._is_stopped = True
        self.tts.stop_playback()
        if self._worker_task and not self._worker_task.done():
            self._worker_task.cancel()

    async def _playback_loop(self) -> None:
        loop = asyncio.get_running_loop()
        while not self._is_stopped:
            sentence = await self._queue.get()
            if sentence is None:
                break
            try:
                wav_path = await self.tts.synthesize(sentence)
                if wav_path and wav_path.exists():
                    proc = self.tts.play_audio(wav_path)
                    if proc:
                        # Wait for this sentence to finish playing before starting the next
                        await loop.run_in_executor(None, proc.wait)
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.warning("Error in sentence TTS streaming: %s", e)


class VoicePipeline:
    """
    Central coordinator for local voice interaction in Astra 2.0.
    """

    def __init__(
        self,
        event_bus: AsyncEventBus,
        stt_engine: Optional[Any] = None,
        tts_engine: Optional[PiperTTS] = None,
        reasoning_engine: Optional[Any] = None,
        capture: Optional[AudioCapture] = None,
        enable_audio_capture: bool = True,
    ) -> None:
        self.bus = event_bus
        self.stt = stt_engine or LocalWhisperSTT()
        self.tts = tts_engine or PiperTTS()
        self.reasoning_engine = reasoning_engine
        self.state = "IDLE"  # IDLE, LISTENING, THINKING, SPEAKING
        self.current_mode = "command"
        self.hold_to_open_delay: float = 2.0
        self._recording_proc: Optional[subprocess.Popen] = None
        self._current_streamer: Optional[SentenceTTSStreamer] = None
        self._latest_transcript: str = ""
        self._latest_query: str = ""
        self._latest_response: str = ""
        self._latest_crux: str = ""
        self._latest_full_response: str = ""
        self._latest_turn_id: float = 0.0
        self._speech_duration: float = 0.0
        self._hold_timer: Optional[asyncio.Task] = None
        self._is_holding_ctrl: bool = False
        # Full Astra Mode: always-on listening gated by a spoken wake word
        self._full_astra_active: bool = False
        self._full_astra_task: Optional[asyncio.Task] = None
        self._full_astra_recording_proc: Optional[subprocess.Popen] = None
        self._wake_followup_until: float = 0.0
        self.wake_word: str = "astra"
        self.wake_word_aliases: List[str] = []
        self.full_astra_vad_rms: float = 0.02
        self.full_astra_silence_ms: int = 700
        self.full_astra_max_utterance_seconds: float = 15.0
        self.full_astra_followup_seconds: float = 8.0
        self._apply_full_astra_settings()

        # Phase 1/2: one capture owner, one turn at a time.
        self._enable_audio_capture = enable_audio_capture
        self._turn: Optional[VoiceTurn] = None
        self._turn_seq = 0
        self.capture = capture or AudioCapture(
            on_speech_start=self._on_capture_speech_start,
            on_utterance=self._on_capture_utterance,
            on_error=self._on_capture_error,
            is_playback_active=self.tts.is_playing,
        )

    async def _transition_state(self, new_state: str) -> None:
        """Transitions state and publishes VoiceStateChanged event."""
        if self.state == new_state:
            return
        old_state = self.state
        self.state = new_state
        self._voice_event("STATE_CHANGED", previous_state=old_state)
        await self.bus.publish(
            VoiceStateChanged(
                state=new_state,
                previous_state=old_state,
            )
        )

    def interrupt(self) -> bool:
        """
        Instant barge-in: cancel the active turn, drop queued speech and kill
        playback. Never waits for generation or synthesis to finish.
        """
        turn = self._turn
        self._turn = None
        if turn is not None:
            turn.cancel.set()
            self._voice_event("RESPONSE_CANCELLED", turn=turn.id)
            task = turn.task
            if task is not None and not task.done() and task is not asyncio.current_task():
                task.cancel()

        streamer = self._current_streamer
        self._current_streamer = None
        if streamer is not None:
            try:
                streamer.stop()
            except Exception:
                pass

        stopped = self.tts.stop_playback()
        previous = self.state
        if previous in ("SPEAKING", "THINKING", "TRANSCRIBING"):
            self.state = "IDLE"
            self.bus.publish_nowait(
                VoiceStateChanged(state="IDLE", previous_state=previous)
            )
            self._voice_event("INTERRUPT", previous_state=previous)
        return stopped

    def _is_caelestia_dashboard_open(self) -> bool:
        """Checks whether Caelestia dashboard drawer is open via Quickshell IPC."""
        try:
            res = subprocess.run(
                ["qs", "-c", "caelestia", "ipc", "call", "drawers", "isOpen", "dashboard"],
                capture_output=True,
                text=True,
                timeout=0.6,
            )
            return res.stdout.strip() == "1"
        except Exception:
            return False

    def _open_caelestia_dashboard(self) -> None:
        """Opens Caelestia dashboard drawer via Quickshell IPC."""
        try:
            subprocess.run(
                ["qs", "-c", "caelestia", "ipc", "call", "drawers", "open", "dashboard"],
                capture_output=True,
                text=True,
                timeout=0.6,
            )
            if not self._is_caelestia_dashboard_open():
                subprocess.run(
                    ["qs", "-c", "caelestia", "ipc", "call", "drawers", "toggle", "dashboard"],
                    capture_output=True,
                    text=True,
                    timeout=0.6,
                )
        except Exception as e:
            logger.warning("Could not open Caelestia dashboard: %s", e)

    async def _start_recording(self, mode: str = "command") -> None:
        """Opens the push-to-talk gate on the shared capture stream."""
        self.current_mode = mode
        # Instant barge-in: speech now supersedes whatever turn is active.
        self.interrupt()
        self._latest_transcript = ""

        await self._transition_state("LISTENING")
        await self.bus.publish(
            CompanionVoiceEvent(action="listening_start", state="down", mode=self.current_mode)
        )

        if self._full_astra_active:
            # Continuous capture already owns the stream; F12 just interrupted.
            self._voice_event("PTT_START", mode="full_astra")
            return

        if self._enable_audio_capture:
            started = await self.ensure_capture()
            if started:
                self.capture.open_gate("ptt")
        self._voice_event("PTT_START", mode=self.current_mode)

    async def _stop_recording_and_process(self, key: str) -> Dict[str, Any]:
        """Ends push-to-talk capture and hands the utterance to transcription."""
        if self.state != "LISTENING":
            return {"status": "ignored", "key": key, "state": self.state}

        await self._transition_state("TRANSCRIBING")
        immediate_prompt = self._latest_transcript or ""
        self._latest_query = immediate_prompt
        await self.bus.publish(
            CompanionVoiceEvent(
                action="listening_stop",
                state="up",
                mode=self.current_mode,
                prompt=immediate_prompt,
                text=immediate_prompt,
            )
        )

        if self._full_astra_active:
            # Continuous capture owns utterance segmentation; the key was only
            # a barge-in trigger.
            self._voice_event("PTT_END", mode="full_astra")
            return {"status": "transcribing", "key": key, "state": self.state}

        # Flush before closing the gate: set_mode() resets the utterance buffer.
        pcm = self.capture.flush_utterance()
        self.capture.set_mode("off")
        self._voice_event("PTT_END", mode=self.current_mode, bytes=len(pcm))
        if not pcm:
            await self._transition_state("IDLE")
            await self.bus.publish(CompanionVoiceEvent(action="no_speech", state="idle"))
        return {"status": "transcribing", "key": key, "state": self.state}

    async def handle_hotkey(self, key: str, state: str) -> Dict[str, Any]:
        """
        Handles Push-to-Talk hardware hotkey events (F12 or Right Ctrl for Command, Right Alt for Dictate).
        Supports:
        - If panel is already open: F12 starts listening immediately.
        - If panel is closed: 2-second hold on F12 opens the Caelestia panel and starts listening.
        - Filter typematic key repeat while key is held down.
        """
        is_ptt = key in ("F12", "f12", "Control_R", "105", "RightCtrl", "ControlRight")
        is_dictate_hotkey = key in ("Alt_R", "108", "RightAlt", "AltRight")

        if state == "down":
            self.interrupt()

        if is_dictate_hotkey:
            if state == "down":
                if self.state == "LISTENING":
                    return {"status": "already_active", "key": key, "state": self.state}
                await self._start_recording("dictate")
                return {"status": "recording_started", "key": key, "state": self.state}
            elif state == "up":
                return await self._stop_recording_and_process(key)

        if is_ptt:
            if state == "down":
                # Typematic key repeat protection: If already holding or already listening, ignore repeated down events
                if self._is_holding_ctrl or self.state == "LISTENING" or (self._hold_timer and not self._hold_timer.done()):
                    return {"status": "already_active", "key": key, "state": self.state}

                self._is_holding_ctrl = True
                if self._hold_timer and not self._hold_timer.done():
                    self._hold_timer.cancel()
                    self._hold_timer = None

                # Check if Caelestia dashboard is currently open
                loop = asyncio.get_running_loop()
                is_open = await loop.run_in_executor(None, self._is_caelestia_dashboard_open)

                if is_open or self.hold_to_open_delay <= 0 or self._full_astra_active:
                    # Panel is already open, hold delay is bypassed, or Full Astra Mode owns
                    # the microphone: start listening immediately without popping the panel.
                    await self._start_recording("command")
                    return {"status": "recording_started", "key": key, "state": self.state}
                else:
                    # Panel is CLOSED: wait hold delay before opening and listening
                    async def _wait_and_open():
                        try:
                            await asyncio.sleep(self.hold_to_open_delay)
                            if self._is_holding_ctrl:
                                await loop.run_in_executor(None, self._open_caelestia_dashboard)
                                await asyncio.sleep(0.1)
                                await self._start_recording("command")
                        except asyncio.CancelledError:
                            pass

                    self._hold_timer = asyncio.create_task(_wait_and_open())
                    return {"status": "holding_wait", "key": key, "state": self.state}

            elif state == "up":
                self._is_holding_ctrl = False
                if self._hold_timer and not self._hold_timer.done():
                    # Released before 2-second hold completed when panel was closed
                    self._hold_timer.cancel()
                    self._hold_timer = None
                    if self.state != "LISTENING":
                        return {"status": "hold_cancelled", "key": key, "state": self.state}

                if self.state == "LISTENING":
                    return await self._stop_recording_and_process(key)

        return {"status": "ignored", "key": key, "state": self.state}

    # --------------------------------------------------------------------------
    # Full Astra Mode: continuous listening gated by a spoken wake word
    # --------------------------------------------------------------------------

    def _apply_full_astra_settings(self) -> None:
        """Loads Full Astra Mode tuning and wake word from central settings."""
        try:
            from astra.config.settings import get_settings

            voice_settings = get_settings().voice
            self.wake_word = (voice_settings.wake_word or "astra").strip().lower()
            self.wake_word_aliases = [
                alias.strip().lower()
                for alias in (voice_settings.wake_word_aliases or [])
                if alias and alias.strip()
            ]
            self.full_astra_vad_rms = float(voice_settings.full_astra_vad_rms)
            self.full_astra_silence_ms = int(voice_settings.full_astra_silence_ms)
            self.full_astra_max_utterance_seconds = float(voice_settings.full_astra_max_utterance_seconds)
            self.full_astra_followup_seconds = float(voice_settings.full_astra_followup_seconds)
        except Exception as e:
            logger.debug("Using built-in Full Astra tuning: %s", e)

    @property
    def is_full_astra_active(self) -> bool:
        """True while Full Astra Mode is continuously listening."""
        return self._full_astra_active

    def full_astra_status(self) -> Dict[str, Any]:
        """Returns the current Full Astra Mode state, wake word, and VAD tuning."""
        return {
            "enabled": self._full_astra_active,
            "state": self.state,
            "wake_word": self.wake_word,
            "wake_word_aliases": list(self.wake_word_aliases),
            "followup_active": time.time() < self._wake_followup_until,
            "vad_rms_threshold": self.full_astra_vad_rms,
            "silence_ms": self.full_astra_silence_ms,
        }

    async def set_full_astra(self, enabled: bool) -> Dict[str, Any]:
        """Starts or stops Full Astra Mode."""
        if enabled:
            return await self.start_full_astra()
        return await self.stop_full_astra()

    async def start_full_astra(self) -> Dict[str, Any]:
        """Engages continuous listening on the shared capture stream."""
        self._apply_full_astra_settings()
        if self._full_astra_active:
            return {"status": "already_listening", **self.full_astra_status()}

        if self._enable_audio_capture:
            if not await self.ensure_capture():
                await self.bus.publish(
                    CompanionVoiceEvent(action="no_microphone", state="idle", mode="command")
                )
                return {"status": "no_microphone", **self.full_astra_status()}
            self.capture.configure(
                speech_on_rms=self.full_astra_vad_rms,
                speech_off_rms=max(0.005, self.full_astra_vad_rms * 0.66),
                end_silence_ms=self.full_astra_silence_ms,
                max_utterance_seconds=self.full_astra_max_utterance_seconds,
            )
            self.capture.set_mode("continuous")

        self._full_astra_active = True
        self._wake_followup_until = 0.0
        await self._transition_state("LISTENING")
        await self.bus.publish(
            CompanionVoiceEvent(action="full_astra_start", state="listening", mode="command")
        )
        self._voice_event("SESSION_STARTED", wake_word=self.wake_word)
        logger.info(
            "Full Astra Mode engaged (continuous capture; '%s' is stripped if spoken).",
            self.wake_word,
        )
        return {"status": "listening", **self.full_astra_status()}

    async def stop_full_astra(self) -> Dict[str, Any]:
        """Disengages continuous listening and releases capture state."""
        was_active = self._full_astra_active
        self._full_astra_active = False
        self._wake_followup_until = 0.0

        self.interrupt()
        if self._enable_audio_capture:
            self.capture.set_mode("off")
            # Release the microphone while nothing is consuming it; a new PTT
            # press or Full Astra toggle starts capture again.
            await self.stop_capture()

        if was_active:
            await self._transition_state("IDLE")
            await self.bus.publish(
                CompanionVoiceEvent(action="full_astra_stop", state="idle", mode="command")
            )
            self._voice_event("SESSION_STOPPED")
            logger.info("Full Astra Mode disengaged.")
        return {"status": "stopped", **self.full_astra_status()}

    def strip_wake_word(self, transcript: str) -> tuple[bool, str]:
        """
        Detects the configured wake word within the first few words of an utterance.
        Supports single words such as "astra", multi-word phrases, and any aliases.
        Returns (addressed, remaining_command) so non-addressed speech is ignored.
        """
        words = transcript.split()
        if not words:
            return False, ""

        tokens = [re.sub(r"[^a-z]", "", word.lower()) for word in words]

        phrases: List[List[str]] = []
        for phrase in [self.wake_word, *self.wake_word_aliases]:
            phrase_tokens = [
                re.sub(r"[^a-z]", "", part.lower())
                for part in str(phrase or "").split()
            ]
            phrase_tokens = [part for part in phrase_tokens if part]
            if phrase_tokens:
                phrases.append(phrase_tokens)

        # Longest phrases first, so multi-word phrases win over shorter aliases.
        phrases.sort(key=len, reverse=True)

        for start in range(min(len(tokens), 4)):
            for phrase_tokens in phrases:
                end = start + len(phrase_tokens)
                if end > len(tokens) or tokens[start:end] != phrase_tokens:
                    continue
                remainder = " ".join(words[end:]).strip()
                return True, remainder.lstrip(" ,.:;!?—-\t")
        return False, ""

    def _stt_payload(self, audio_bytes: bytes) -> bytes:
        """Returns audio STT can decode: containers pass through, PCM is wrapped."""
        if looks_like_audio_container(audio_bytes):
            return audio_bytes
        capture = getattr(self, "capture", None)
        cfg = getattr(capture, "config", None)
        try:
            sample_rate = int(getattr(cfg, "sample_rate", 16000) or 16000)
        except (TypeError, ValueError):
            sample_rate = 16000
        big_endian = getattr(capture, "_pcm_endian", ">") == ">"
        return pcm_to_wav(audio_bytes, sample_rate, big_endian)

    async def _transcribe_segment(self, audio_bytes: bytes) -> str:
        """Transcribes a continuous-mode utterance without publishing input events."""
        if not audio_bytes:
            return ""
        audio_bytes = self._stt_payload(audio_bytes)
        logger.info("voice_event TRANSCRIBE_SEGMENT_START bytes=%d", len(audio_bytes))
        loop = asyncio.get_running_loop()
        try:
            from astra.perception.voice import LocalWhisperSTT

            if not isinstance(self.stt, LocalWhisperSTT):
                return (await loop.run_in_executor(None, self.stt.transcribe, audio_bytes) or "").strip()

            client = None
            try:
                from astra.brain.llm import get_llm_client

                candidate = get_llm_client()
                if getattr(candidate, "is_cloud", False) and getattr(candidate, "supports_transcription", False):
                    client = candidate
            except Exception:
                pass

            if client:
                try:
                    return (await client.transcribe_audio_async(audio_bytes) or "").strip()
                except Exception as e:
                    logger.warning("Cloud transcription failed; falling back to local Whisper: %s", e, exc_info=True)
            return (await loop.run_in_executor(None, self.stt.transcribe, audio_bytes) or "").strip()
        except Exception as e:
            logger.warning("Full Astra transcription failed: %s", e, exc_info=True)
            self._voice_event("TRANSCRIPTION_ERROR", bytes=len(audio_bytes), error=str(e))
            return ""

    async def _run_full_astra_command(self, transcript: str) -> None:
        """Backwards-compatible entry point for a spoken Full Astra turn."""
        await self._run_turn(transcript)

    async def _live_stream_transcribe(self) -> None:
        """Polls the live recording buffer periodically to publish real-time interim transcripts."""
        mic_file = Path("/tmp/astra_mic.wav")
        last_len = 0
        loop = asyncio.get_running_loop()

        # Allow initial 200ms of mic input to buffer
        await asyncio.sleep(0.2)

        while self.state == "LISTENING":
            await asyncio.sleep(0.2)
            if self.state != "LISTENING" or not mic_file.exists():
                break

            try:
                cur_size = mic_file.stat().st_size
                if cur_size < 44 + 6400:  # ~200ms of audio
                    continue

                if cur_size > last_len + 4000:  # ~125ms new audio
                    last_len = cur_size
                    with open(mic_file, "rb") as f:
                        raw_bytes = f.read()

                    fixed_wav = fix_wav_header(raw_bytes)
                    if not fixed_wav:
                        continue

                    interim = ""
                    client = None
                    try:
                        from astra.brain.llm import get_llm_client
                        c = get_llm_client()
                        if getattr(c, "is_cloud", False) and getattr(c, "supports_transcription", False):
                            client = c
                    except Exception:
                        pass

                    if client:
                        try:
                            interim = await client.transcribe_audio_async(fixed_wav)
                        except Exception:
                            interim = await loop.run_in_executor(
                                None,
                                lambda: self.stt.transcribe(fixed_wav),
                            )
                    else:
                        interim = await loop.run_in_executor(
                            None,
                            lambda: self.stt.transcribe(fixed_wav),
                        )

                    interim = (interim or "").strip()
                    if interim and self.state == "LISTENING":
                        self._latest_transcript = interim
                        self._latest_query = interim
                        logger.info("Live interim transcript: '%s'", interim)
                        await self.bus.publish(
                            CompanionVoiceEvent(action="interim_transcript", text=interim, prompt=interim)
                        )
            except Exception as e:
                logger.debug("Interim transcribe error: %s", e)

    async def _process_ptt_audio(self, audio_bytes: bytes) -> None:
        """Runs a finished push-to-talk utterance through the selected mode."""
        if not audio_bytes:
            await self._transition_state("IDLE")
            await self.bus.publish(CompanionVoiceEvent(action="no_speech", state="idle"))
            return

        res = await self.transcribe_audio(audio_bytes)
        transcript = (res.get("transcript") or "").strip()
        if not transcript:
            await self._transition_state("IDLE")
            await self.bus.publish(CompanionVoiceEvent(action="no_speech", state="idle"))
            return

        self._latest_transcript = transcript
        self._latest_query = transcript
        await self._transition_state("THINKING")
        self._voice_event("TRANSCRIPT_READY", source="ptt", transcript=transcript[:200])
        logger.info("PTT voice transcript: '%s' [mode=%s]", transcript, self.current_mode)
        await self.bus.publish(
            CompanionVoiceEvent(action="transcript", prompt=transcript, mode=self.current_mode)
        )

        loop = asyncio.get_running_loop()
        if self.current_mode == "dictate":
            # Dictate directly into active Wayland window with smart cleanup (filler removal, corrections, formatting)
            cleaned = clean_dictation(transcript)
            logger.info("Dictation: raw='%s' -> cleaned='%s'", transcript, cleaned)
            astra_bin = Path(__file__).resolve().parent.parent.parent.parent / "bin" / "wtype"
            wtype_bin = str(astra_bin) if astra_bin.exists() else (shutil.which("wtype") or "wtype")
            try:
                await loop.run_in_executor(
                    None,
                    lambda: subprocess.run([wtype_bin, "-d", "10", cleaned + " "], check=False),
                )
            except Exception as e:
                logger.warning("Could not type text via wtype: %s", e)
            await self.bus.publish(CompanionVoiceEvent(action="dictated", typed=cleaned, prompt=transcript))
            await self._transition_state("IDLE")

        elif self.current_mode == "write" or transcript.lower().startswith(("write ", "draft ", "take a note ", "compose ")):
            # Write mode: "Notes, replies, emails and posts, written by an AI that runs on your PC, in your own voice."
            if self.reasoning_engine:
                try:
                    await self._transition_state("SPEAKING")
                    # Tell reasoning engine to write the requested text concisely without chat preamble
                    write_prompt = (
                        f"You are an expert AI ghostwriter. Write the first draft requested below directly. "
                        f"Do NOT include any greetings, preambles, conversational chit-chat, or explanations like 'Here is your draft:'. "
                        f"Write ONLY the draft content itself in a clean, natural human voice.\n\n"
                        f"Request: {transcript}"
                    )
                    res = await self.reasoning_engine.execute_turn(write_prompt)
                    draft = (res.get("content") or "").strip()
                    # Strip any markdown code fence wrapping if present
                    if draft.startswith("```") and draft.endswith("```"):
                        lines = draft.split("\n")[1:-1]
                        draft = "\n".join(lines).strip()

                    logger.info("Generated write draft: '%s'", draft)
                    # Copy to system clipboard
                    try:
                        subprocess.run(["wl-copy", draft], check=False)
                    except Exception:
                        pass

                    # Paste draft into the focused window using Ctrl+V
                    astra_bin = Path(__file__).resolve().parent.parent.parent.parent / "bin" / "wtype"
                    wtype_bin = str(astra_bin) if astra_bin.exists() else (shutil.which("wtype") or "wtype")
                    try:
                        await loop.run_in_executor(
                            None,
                            lambda: subprocess.run([wtype_bin, "-M", "ctrl", "-k", "v", "-m", "ctrl"], check=False),
                        )
                    except Exception as e:
                        logger.warning("Could not paste draft via wtype: %s", e)

                    dur = max(1.5, len(draft.split()) * 0.35)
                    await self.bus.publish(
                        CompanionVoiceEvent(action="reply", response=draft, prompt=transcript, duration=dur)
                    )
                except Exception as e:
                    logger.error("Write mode execution error: %s", e)
            await self._transition_state("IDLE")

        elif self.current_mode == "read":
            # Read aloud active app text
            try:
                paste_res = subprocess.run(["wl-paste", "--primary", "-t", "text/plain"], capture_output=True, text=True, check=False)
                txt = paste_res.stdout.strip()
                if not txt or txt == "Nothing is copied":
                    paste_res = subprocess.run(["wl-paste", "-t", "text/plain"], capture_output=True, text=True, check=False)
                    txt = paste_res.stdout.strip()
                if txt and txt != "Nothing is copied":
                    wav = await self.tts.synthesize(txt)
                    self.tts.play_audio(wav)
                    dur = max(1.5, len(txt.split()) * 0.35)
                    await self.bus.publish(CompanionVoiceEvent(action="reply", response=txt, prompt="Selected Text", duration=dur))
            except Exception as e:
                logger.error("Read aloud error: %s", e)
            await self._transition_state("IDLE")

        else:
            await self._run_turn(transcript, announce=False)

    # --------------------------------------------------------- capture plumbing
    async def ensure_capture(self) -> bool:
        """Starts the shared capture stream on first use."""
        if not self._enable_audio_capture:
            return False
        if self.capture.is_running:
            return True
        return await self.capture.start()

    async def stop_capture(self) -> None:
        """Releases the microphone and capture worker (session teardown)."""
        await self.capture.stop()

    def attach_streamer(self, streamer: "SentenceTTSStreamer") -> None:
        """Registers an external streaming TTS player so barge-in can stop it."""
        if self._current_streamer is not None and self._current_streamer is not streamer:
            try:
                self._current_streamer.stop()
            except Exception:
                pass
        self._current_streamer = streamer

    def detach_streamer(self, streamer: "SentenceTTSStreamer") -> None:
        if self._current_streamer is streamer:
            self._current_streamer = None

    def _voice_event(self, name: str, **fields: Any) -> None:
        """Structured one-line log for every voice event and state transition."""
        payload: Dict[str, Any] = {
            "event": name,
            "state": self.state,
            "turn": self._turn.id if self._turn else None,
            "ts": round(time.time(), 3),
        }
        payload.update(fields)
        try:
            logger.info("voice_event %s", json.dumps(payload, default=str))
        except Exception:
            logger.info("voice_event %s %s", name, fields)

    def _begin_turn(self) -> VoiceTurn:
        self._turn_seq += 1
        previous = self._turn
        if previous is not None and not previous.cancel.is_set():
            previous.cancel.set()
        turn = VoiceTurn(id=f"t{self._turn_seq}-{uuid.uuid4().hex[:6]}")
        self._turn = turn
        return turn

    def _turn_is_current(self, turn: VoiceTurn) -> bool:
        return self._turn is turn and not turn.cancel.is_set()

    # ----------------------------------------------------------- capture events
    async def _on_capture_speech_start(self) -> None:
        self._voice_event("USER_SPEECH_STARTED")
        if self.state in ("SPEAKING", "THINKING", "TRANSCRIBING"):
            self.interrupt()
        if self.state != "LISTENING":
            await self._transition_state("LISTENING")

    async def _on_capture_utterance(self, pcm: bytes, source: str) -> None:
        utterance_id = f"u{int(time.time() * 1000)}"
        logger.info("voice_event CAPTURE_UTTERANCE_RECEIVED id=%s source=%s bytes=%d", utterance_id, source, len(pcm) if pcm else 0)
        if not pcm:
            logger.info("voice_event CAPTURE_UTTERANCE_EMPTY id=%s", utterance_id)
            return
        if source == "ptt":
            await self._process_ptt_audio(pcm)
            return
        if not self._full_astra_active:
            logger.info("voice_event FULL_ASTRA_INACTIVE_DROP id=%s", utterance_id)
            return
        self._voice_event(
            "TRANSCRIPTION_STARTED", utterance=utterance_id, bytes=len(pcm)
        )
        transcript = (await self._transcribe_segment(pcm)).strip()
        self._voice_event(
            "TRANSCRIPTION_COMPLETED",
            utterance=utterance_id,
            empty=not bool(transcript),
            transcript=transcript[:200],
        )
        if not transcript:
            if self.state not in ("SPEAKING", "THINKING") and self._full_astra_active:
                await self._transition_state("LISTENING")
            return
        addressed, command = self.strip_wake_word(transcript)
        logger.info("voice_event FULL_ASTRA_WAKE_WORD id=%s addressed=%s command=%r", utterance_id, addressed, (command or transcript)[:200])
        if addressed and not command:
            self._voice_event("WAKE_WORD_ONLY")
            return
        command = command or transcript
        self._latest_transcript = transcript
        self._voice_event("TRANSCRIPT_READY", source="full_astra", transcript=command[:200])
        self._voice_event("FULL_ASTRA_RUN_TURN_ENTRY", utterance=utterance_id, command=command[:200])
        await self._run_turn(command)

    async def _on_capture_error(self, message: str) -> None:
        self._voice_event("CAPTURE_ERROR", message=message)
        await self.bus.publish(
            CompanionVoiceEvent(action="no_microphone", state="idle", mode=self.current_mode)
        )

    # --------------------------------------------------------------- turn loop
    async def _run_turn(self, transcript: str, announce: bool = True) -> None:
        """Generates and speaks one reply, cancellable by a newer turn."""
        logger.info("voice_event RUN_TURN_ENTRY transcript=%r full_astra=%s", transcript[:200], self._full_astra_active)
        if not self.reasoning_engine:
            logger.warning("voice_event RUN_TURN_NO_ENGINE")
            await self._transition_state("LISTENING" if self._full_astra_active else "IDLE")
            return
        turn = self._begin_turn()
        turn.task = asyncio.current_task()
        self.current_mode = "command"
        self._latest_query = transcript
        await self._transition_state("THINKING")
        if announce:
            await self.bus.publish(
                CompanionVoiceEvent(action="transcript", prompt=transcript, mode="command")
            )
        self._voice_event("RESPONSE_STARTED", turn=turn.id, query=transcript[:200])
        loop = asyncio.get_running_loop()
        try:
            selected_tools = None
            if hasattr(self.reasoning_engine, "select_tools_for_turn"):
                selected_tools = self.reasoning_engine.select_tools_for_turn(transcript)

            logger.info("voice_event RUN_TURN_REASONING_START")
            result = await asyncio.wait_for(
                self.reasoning_engine.execute_turn(transcript, tools=selected_tools),
                timeout=60.0,
            )
            logger.info("voice_event RUN_TURN_REASONING_DONE")
            if not self._turn_is_current(turn):
                self._voice_event("STALE_TURN_DROPPED", turn=turn.id)
                return

            full_reply = (result.get("content") or "I'm with you.").strip()
            from astra.voice.text_cleaner import extract_crux

            crux = extract_crux(full_reply)
            duration = max(1.5, len(crux.split()) * 0.35)
            self._latest_response = crux
            self._latest_crux = crux
            self._latest_full_response = full_reply
            self._latest_turn_id = time.time()
            self._speech_duration = duration

            await self._transition_state("SPEAKING")
            await self.bus.publish(
                CompanionVoiceEvent(
                    action="reply",
                    response=crux,
                    crux=crux,
                    full_response=full_reply,
                    prompt=transcript,
                    duration=duration,
                )
            )
            logger.info("voice_event RUN_TURN_TTS_SYNTHESIZE_START")
            wav = await self.tts.synthesize(crux)
            logger.info("voice_event RUN_TURN_TTS_SYNTHESIZE_DONE path=%s", wav)
            if not self._turn_is_current(turn):
                self._voice_event("STALE_TURN_DROPPED", turn=turn.id)
                return
            proc = self.tts.play_audio(wav)
            if proc:
                logger.info("voice_event RUN_TURN_PLAYBACK_START pid=%s", getattr(proc, "pid", None))
                self._voice_event("PLAYBACK_STARTED", turn=turn.id)
                try:
                    await loop.run_in_executor(None, proc.wait)
                except Exception:
                    pass
                logger.info("voice_event RUN_TURN_PLAYBACK_FINISHED")
                self._voice_event("PLAYBACK_FINISHED", turn=turn.id)
            else:
                # Chain visible in one place: speech -> turn -> no audible output.
                self._voice_event(
                    "PLAYBACK_UNAVAILABLE", turn=turn.id, wav=str(wav), reason="no_player_or_missing_file"
                )
        except asyncio.CancelledError:
            self._voice_event("RESPONSE_CANCELLED", turn=turn.id)
            raise
        except asyncio.TimeoutError:
            logger.error("Voice command execution timed out after 60s: '%s'", transcript)
            if self._turn_is_current(turn):
                err = "The request timed out while waiting for the AI model to respond."
                self._latest_response = err
                self._latest_crux = err
                self._latest_full_response = err
                self._latest_turn_id = time.time()
                await self._transition_state("SPEAKING")
                await self.bus.publish(
                    CompanionVoiceEvent(
                        action="reply", response=err, crux=err, prompt=transcript, duration=3.0
                    )
                )
        except Exception as exc:
            logger.error("Voice command execution error: %s", exc)
            if self._turn_is_current(turn):
                err = "Sorry, I ran into an error processing that request."
                self._latest_response = err
                self._latest_crux = err
                self._latest_full_response = err
                self._latest_turn_id = time.time()
                await self._transition_state("SPEAKING")
                await self.bus.publish(
                    CompanionVoiceEvent(
                        action="reply", response=err, crux=err, prompt=transcript, duration=3.0
                    )
                )
        finally:
            if self._turn is turn:
                self._turn = None
                try:
                    if self._full_astra_active:
                        await self._transition_state("LISTENING")
                    else:
                        await self._transition_state("IDLE")
                except Exception:
                    pass

    async def transcribe_audio(self, audio_bytes: bytes) -> Dict[str, Any]:
        """
        Transcribes audio bytes in memory using Groq Whisper (cloud) or faster-whisper (local).
        """
        if not audio_bytes:
            return {"status": "error", "message": "Empty audio payload"}

        audio_bytes = self._stt_payload(audio_bytes)
        t_start = time.perf_counter()
        loop = asyncio.get_running_loop()

        try:
            transcript = ""
            from astra.perception.voice import LocalWhisperSTT
            if not isinstance(self.stt, LocalWhisperSTT):
                transcript = await loop.run_in_executor(None, self.stt.transcribe, audio_bytes)
            else:
                client = None
                try:
                    from astra.brain.llm import get_llm_client
                    c = get_llm_client()
                    if getattr(c, "is_cloud", False) and getattr(c, "supports_transcription", False):
                        client = c
                except Exception:
                    pass

                if client:
                    try:
                        transcript = await client.transcribe_audio_async(audio_bytes)
                    except Exception as e:
                        logger.warning("Cloud whisper error, falling back to local: %s", e)
                        transcript = await loop.run_in_executor(None, self.stt.transcribe, audio_bytes)
                else:
                    transcript = await loop.run_in_executor(None, self.stt.transcribe, audio_bytes)

            duration_ms = (time.perf_counter() - t_start) * 1000.0

            # Emit VoiceInputReceived event
            await self.bus.publish(
                VoiceInputReceived(
                    transcript=transcript,
                    duration_ms=duration_ms,
                    confidence=1.0,
                    raw_audio_bytes_length=len(audio_bytes),
                )
            )

            return {
                "status": "success",
                "transcript": transcript,
                "duration_ms": duration_ms,
            }
        except Exception as e:
            logger.error("Transcription error: %s", e)
            return {"status": "error", "message": str(e)}

    async def speak_text(self, text: str, play_audio: bool = True) -> Dict[str, Any]:
        """
        Synthesizes text using Piper TTS and optionally streams directly to PipeWire.
        """
        # If another utterance is speaking, stop it
        self.interrupt()

        wav_path = await self.tts.synthesize(text)

        if play_audio and wav_path.exists():
            await self._transition_state("SPEAKING")
            proc = self.tts.play_audio(wav_path)
            if proc:
                async def _wait_and_idle() -> None:
                    try:
                        loop = asyncio.get_running_loop()
                        await loop.run_in_executor(None, proc.wait)
                    except Exception:
                        pass
                    finally:
                        if self.state == "SPEAKING":
                            await self._transition_state("IDLE")

                asyncio.create_task(_wait_and_idle())
            else:
                await self._transition_state("IDLE")

            return {
                "status": "playing",
                "audio_path": str(wav_path),
                "pid": proc.pid if proc else None,
            }

        return {
            "status": "synthesized",
            "audio_path": str(wav_path),
        }
