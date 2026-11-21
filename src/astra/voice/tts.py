"""
Astra Neural Voice Synthesis (TTS) Module.
Provides high-fidelity speech synthesis using edge-tts with disk caching and desktop system audio playback.
"""

import asyncio
import hashlib
import os
import re
import subprocess
from pathlib import Path
from typing import Optional

from astra.config.config import get_config
from astra.utils.logging import setup_logger

logger = setup_logger("astra.voice.tts")

DEFAULT_VOICE = "en-US-AriaNeural"  # Clear, natural, professional AI voice


def clean_text_for_speech(raw: str) -> str:
    """Strips markdown code blocks, symbols, and formatting for natural speech."""
    if not raw:
        return ""
    text = re.sub(r"```[\s\S]*?```", "Code block omitted.", raw)
    text = re.sub(r"`([^`]+)`", r"\1", text)
    text = re.sub(r"[◈•*#~_◆⌥➤]", " ", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"https?://\S+", "link", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


class TTSEngine:
    """Manages audio generation, caching, and playback."""

    def __init__(self, cache_dir: Optional[Path] = None, voice: str = DEFAULT_VOICE) -> None:
        config = get_config()
        self.cache_dir = cache_dir or (config.data_dir / "tts_cache")
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.voice = voice

    def _get_cache_path(self, text: str) -> Path:
        key = hashlib.sha256(f"{self.voice}:{text}".encode("utf-8")).hexdigest()
        return self.cache_dir / f"{key}.mp3"

    async def synthesize(self, text: str) -> Optional[bytes]:
        """Synthesizes text to MP3 audio bytes using edge-tts with caching."""
        cleaned = clean_text_for_speech(text)
        if not cleaned:
            return None

        # Shorten very long texts to first ~350 characters for voice responsiveness
        if len(cleaned) > 400:
            cleaned = cleaned[:400].rsplit(".", 1)[0] + "."

        cache_file = self._get_cache_path(cleaned)
        if cache_file.exists() and cache_file.stat().st_size > 0:
            try:
                return cache_file.read_bytes()
            except OSError:
                pass

        try:
            import edge_tts
            communicate = edge_tts.Communicate(cleaned, self.voice)
            await communicate.save(str(cache_file))
            if cache_file.exists():
                return cache_file.read_bytes()
        except Exception as e:
            logger.warning(f"TTS synthesis error: {e}")

        return None

    def play_system_audio(self, mp3_path: Path) -> None:
        """Plays audio directly through the Linux desktop audio pipeline (PipeWire/ALSA)."""
        if not mp3_path.exists():
            return

        for player in ["pw-play", "mpv", "ffplay", "aplay"]:
            if player == "pw-play":
                cmd = ["pw-play", str(mp3_path)]
            elif player == "mpv":
                cmd = ["mpv", "--no-video", "--really-quiet", "--no-config", "--script-opts=mpris-enable=no", str(mp3_path)]
            elif player == "ffplay":
                cmd = ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", str(mp3_path)]
            else:
                cmd = ["aplay", "-q", str(mp3_path)]

            try:
                subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                logger.info(f"Dispatched audio playback via {player}")
                break
            except (FileNotFoundError, OSError):
                continue

    async def speak_system_async(self, text: str) -> float:
        """Synthesizes text and dispatches audio to Linux desktop speakers. Returns approximate duration in seconds."""
        cleaned = clean_text_for_speech(text)
        if not cleaned:
            return 0.0

        if len(cleaned) > 400:
            cleaned = cleaned[:400].rsplit(".", 1)[0] + "."

        cache_file = self._get_cache_path(cleaned)
        if not cache_file.exists():
            await self.synthesize(cleaned)

        words = cleaned.split()
        duration_sec = max(1.5, len(words) * 0.35)

        if cache_file.exists() and cache_file.stat().st_size > 0:
            self.play_system_audio(cache_file)

        return duration_sec
