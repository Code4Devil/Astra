"""
Unit tests for Perception (Text, Voice, Vision) and Communication interfaces.
"""

import unittest
from astra.perception.text import TextPerception
from astra.perception.voice import CloudWhisperSTT, STTUnavailableError, VoicePerception
from astra.perception.vision import VisionPerception
from astra.communication.voice import VoiceOutput
from astra.communication.notifications import DesktopNotifier


class _FakeWhisperClient:
    """Minimal stand-in for UnifiedLLMClient's transcription interface."""
    supports_transcription = True

    def transcribe_audio(self, audio_data: bytes) -> str:
        return "Astra open the browser"


class TestPerceptionAndCommunication(unittest.TestCase):
    def test_perception_layers(self):
        text_p = TextPerception()
        self.assertEqual(text_p.process_text("  hello world  "), "hello world")

        # A configured STT engine produces the transcript.
        voice_p = VoicePerception(CloudWhisperSTT(_FakeWhisperClient()))
        self.assertIn("Astra", voice_p.process_audio(b"audio_bytes"))

        # Without an engine, voice input must fail loudly instead of faking a transcript.
        with self.assertRaises(STTUnavailableError):
            VoicePerception().process_audio(b"audio_bytes")

        vision_p = VisionPerception()
        vis_data = vision_p.analyze_image(b"fake_frame")
        self.assertIn("objects_detected", vis_data)

    def test_communication_layers(self):
        voice_out = VoiceOutput()
        self.assertTrue(voice_out.speak("System ready"))

        notifier = DesktopNotifier()
        self.assertTrue(notifier.notify("Astra", "Task complete"))


if __name__ == "__main__":
    unittest.main()
