"""
Piper Neural Text-to-Speech Engine with Audio Caching and Instant Barge-In for Astra 2.0.

Provides offline neural speech synthesis:
- Text normalization via clean_for_speech.
- Audio disk caching keyed by SHA-256 hash (eliminates repeated synthesis latency).
- Piper ONNX engine with edge-tts / silent WAV fallback.
- Native PipeWire audio playback via pw-play.
- Instant barge-in cancellation (SIGTERM to active audio sink).
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import shutil
import struct
import subprocess
import wave
from pathlib import Path
from typing import Optional

from astra.config.xdg import get_cache_dir
from astra.voice.text_cleaner import clean_for_speech

logger = logging.getLogger(__name__)

# Alias for backwards compatibility
clean_text_for_speech = clean_for_speech


def create_minimal_wav(file_path: Path, duration_seconds: float = 0.5, sample_rate: int = 16000) -> None:
    """Generates a minimal valid mono WAV file for fallback or headless testing."""
    file_path.parent.mkdir(parents=True, exist_ok=True)
    num_samples = int(duration_seconds * sample_rate)
    with wave.open(str(file_path), "wb") as wav:
        wav.setnchannels(1)  # Mono
        wav.setsampwidth(2)  # 16-bit
        wav.setframerate(sample_rate)
        # Write silence
        data = struct.pack(f"<{num_samples}h", *([0] * num_samples))
        wav.writeframes(data)


class PiperTTS:
    """
    Neural Text-to-Speech engine supporting Edge-TTS natural neural voices (ChatGPT style)
    and Piper offline ONNX models.
    """

    def __init__(
        self,
        voice_model: Optional[str] = None,
        cache_dir: Optional[Path] = None,
    ) -> None:
        self.voice_model = voice_model or os.getenv("ASTRA_TTS_VOICE", "en-US-AvaNeural")
        self.speech_rate = os.getenv("ASTRA_TTS_RATE", "+10%")
        self.speech_pitch = os.getenv("ASTRA_TTS_PITCH", "+0Hz")
        if cache_dir is not None:
            self.cache_dir = Path(cache_dir)
        else:
            try:
                self.cache_dir = get_cache_dir() / "tts_cache"
                self.cache_dir.mkdir(parents=True, exist_ok=True)
            except Exception:
                self.cache_dir = Path(f"/tmp/astra-{os.getuid()}/tts_cache")
                self.cache_dir.mkdir(parents=True, exist_ok=True)

        self._current_player_process: Optional[subprocess.Popen] = None

    def get_cache_path(self, text: str, ext: Optional[str] = None) -> Path:
        """Computes deterministic cache path based on SHA-256 hash of voice, rate, and text."""
        if ext is None:
            ext = "mp3" if "Neural" in self.voice_model else "wav"
        h = hashlib.sha256(f"{self.voice_model}:{self.speech_rate}:{text}".encode("utf-8")).hexdigest()
        return self.cache_dir / f"{h[:16]}.{ext}"

    async def synthesize(self, raw_text: str) -> Path:
        """
        Synthesizes speech for the provided text, checking the disk cache first.
        Prioritizes edge-tts neural voices (like en-US-AvaNeural) for natural ChatGPT-style cadence,
        falling back to local Piper or minimal wav.
        Returns the path to the output audio file.
        """
        cleaned = clean_for_speech(raw_text)
        if not cleaned:
            cleaned = "Got it."

        ext = "mp3" if "Neural" in self.voice_model else "wav"
        cache_path = self.get_cache_path(cleaned, ext)
        if cache_path.exists() and cache_path.stat().st_size > 44:
            logger.debug("TTS cache hit for text hash %s", cache_path.stem)
            return cache_path

        loop = asyncio.get_running_loop()
        self.cache_dir.mkdir(parents=True, exist_ok=True)

        # 1. Edge-TTS for natural neural voices (when voice_model has 'Neural' or explicit cloud voice)
        if "Neural" in self.voice_model:
            try:
                import edge_tts

                communicate = edge_tts.Communicate(
                    cleaned,
                    self.voice_model,
                    rate=self.speech_rate,
                    pitch=self.speech_pitch,
                )
                # Atomic write: a cancelled synthesis must never leave a partial
                # file that later passes the cache-existence check.
                part_path = cache_path.with_name(cache_path.name + ".part")
                ok = False
                try:
                    await communicate.save(str(part_path))
                    ok = part_path.exists() and part_path.stat().st_size > 100
                    if ok:
                        os.replace(part_path, cache_path)
                finally:
                    if not ok:
                        try:
                            part_path.unlink(missing_ok=True)
                        except Exception:
                            pass
                if ok:
                    logger.info("Synthesized speech via edge-tts (%s): %s", self.voice_model, cache_path.name)
                    return cache_path
            except Exception as e:
                logger.debug("edge-tts synthesis unavailable: %s", e)

        # 2. Try Piper binary if available on system
        piper_bin = shutil.which("piper")
        if piper_bin:
            try:
                cmd = [piper_bin, "--model", self.voice_model, "--output_file", str(cache_path)]
                res = await loop.run_in_executor(
                    None,
                    lambda: subprocess.run(
                        cmd,
                        input=cleaned.encode("utf-8"),
                        capture_output=True,
                        check=False,
                        timeout=10.0,
                    ),
                )
                if res.returncode == 0 and cache_path.exists():
                    logger.info("Synthesized speech via Piper: %s", cache_path.name)
                    return cache_path
            except Exception as e:
                logger.warning("Piper synthesis failed: %s; falling back...", e)

        # 3. Deterministic local audio fallback (guarantees offline reliability)
        await loop.run_in_executor(None, create_minimal_wav, cache_path, 0.4)
        return cache_path

    def play_audio(self, audio_path: Path) -> Optional[subprocess.Popen]:
        """
        Plays audio using PipeWire (pw-play) or PulseAudio (paplay).
        Stores the active process handle for instant barge-in interruptibility.
        """
        # Stop any existing playback first
        self.stop_playback()

        if not audio_path.exists():
            logger.warning("Cannot play non-existent audio file: %s", audio_path)
            return None

        player_bin = shutil.which("pw-play") or shutil.which("paplay") or shutil.which("aplay")
        if not player_bin:
            logger.debug("No native audio player (pw-play/paplay/aplay) found; playback simulated.")
            return None

        cmd = [player_bin, str(audio_path)]
        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            self._current_player_process = proc
            return proc
        except Exception as e:
            logger.warning("Failed to start audio playback via %s: %s", player_bin, e)
            return None

    def is_playing(self) -> bool:
        """True while an audio player process is still running."""
        proc = self._current_player_process
        if proc is None:
            return False
        try:
            return proc.poll() is None
        except Exception:
            return False

    def stop_playback(self) -> bool:
        """
        Instant Barge-In Interrupt: Immediately terminates any actively playing audio stream.
        """
        if self._current_player_process and self._current_player_process.poll() is None:
            try:
                self._current_player_process.terminate()
                self._current_player_process.kill()
                logger.info("Instant barge-in: Terminated active audio playback process (PID %d)", self._current_player_process.pid)
                self._current_player_process = None
                return True
            except Exception as e:
                logger.debug("Error terminating audio player process: %s", e)
        self._current_player_process = None
        return False


class TTSEngine(PiperTTS):
    """Backwards compatibility adapter for Astra v1 communication server."""

    def play_system_audio(self, mp3_or_wav_path: Path) -> None:
        self.play_audio(mp3_or_wav_path)

    async def speak_system_async(self, text: str) -> float:
        cleaned = clean_for_speech(text)
        if not cleaned:
            return 0.0
        wav_path = await self.synthesize(cleaned)
        self.play_audio(wav_path)
        words = cleaned.split()
        return max(1.5, len(words) * 0.35)
