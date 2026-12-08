"""
Astra 2.0 Voice Subsystem.

Provides offline neural speech recognition (faster-whisper), neural speech synthesis (Piper),
push-to-talk gating, and instant barge-in interruptibility.
"""

from astra.voice.pipeline import VoicePipeline
from astra.voice.text_cleaner import clean_for_speech
from astra.voice.tts import PiperTTS

__all__ = ["VoicePipeline", "PiperTTS", "clean_for_speech"]
