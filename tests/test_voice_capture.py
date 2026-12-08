"""
Unit tests for the continuous capture subsystem (Phase 1).

These run entirely on synthetic PCM: no microphone, no subprocess and no
audio device is touched.
"""

import asyncio
import struct
import unittest

from astra.voice.capture import (
    AudioCapture,
    CaptureConfig,
    add_dc_offset,
    make_test_tone,
)

FRAME = 640  # 20 ms of 16 kHz mono s16
DEVICE_DC = 6881  # measured bias of this machine's default source


def tone(amplitude: int = 4000, frames: int = 1) -> bytes:
    return make_test_tone(amplitude, frames, FRAME)


def silence(frames: int = 1) -> bytes:
    return b"\x00" * FRAME * frames


class TestAudioCapture(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.starts = 0
        self.utterances = []
        self.errors = []
        self.playback = False
        self.capture = AudioCapture(
            on_speech_start=self._on_start,
            on_utterance=self._on_utterance,
            on_error=self._on_error,
            is_playback_active=lambda: self.playback,
            config=CaptureConfig(
                pre_roll_ms=100,
                speech_trigger_frames=3,
                end_silence_ms=100,
            ),
            command=["true"],
        )
        # Tests drive the frame loop directly instead of starting a recorder.
        self.capture._loop = asyncio.get_running_loop()
        self.capture._running = True

    async def asyncTearDown(self):
        self.capture._running = False

    async def _on_start(self):
        self.starts += 1

    async def _on_utterance(self, pcm: bytes, source: str):
        self.utterances.append((pcm, source))

    async def _on_error(self, message: str):
        self.errors.append(message)

    async def feed(self, data: bytes) -> None:
        self.capture.feed_pcm(data)
        await self.capture.pump()
        await self.capture.wait_for_callbacks()

    async def test_speech_onset_triggers_after_three_frames(self):
        self.capture.set_mode("ptt")
        await self.feed(tone(frames=2))
        self.assertEqual(self.starts, 0)
        await self.feed(tone(frames=1))
        self.assertEqual(self.starts, 1)

    async def test_pre_roll_included_before_onset(self):
        self.capture.set_mode("continuous")
        await self.feed(silence(frames=5))
        await self.feed(tone(frames=3))
        self.assertEqual(self.starts, 1)

        await self.feed(silence(frames=6))
        self.assertEqual(len(self.utterances), 1)
        pcm, source = self.utterances[0]
        self.assertEqual(source, "full_astra")
        # Pre-roll keeps a fixed 100 ms window, so the utterance holds the
        # 5 buffered frames (silence immediately before onset + the 3 trigger
        # frames) followed by the 5 trailing silence frames that ended it.
        self.assertEqual(len(pcm), FRAME * 10)
        self.assertEqual(AudioCapture._rms(pcm[:FRAME]), 0.0)

    async def test_continuous_utterance_ends_after_silence(self):
        self.capture.set_mode("continuous")
        await self.feed(tone(frames=4))
        self.assertEqual(self.utterances, [])
        await self.feed(silence(frames=6))
        self.assertEqual(len(self.utterances), 1)
        await self.feed(silence(frames=4))
        self.assertEqual(len(self.utterances), 1)

    async def test_push_to_talk_flush_emits_once(self):
        self.capture.set_mode("ptt")
        await self.feed(tone(frames=5))
        self.assertEqual(self.utterances, [])

        pcm = self.capture.flush_utterance()
        await self.capture.wait_for_callbacks()
        self.assertGreater(len(pcm), FRAME)
        self.assertEqual(len(self.utterances), 1)
        self.assertEqual(self.utterances[0][1], "ptt")

        self.capture.flush_utterance()
        await self.capture.wait_for_callbacks()
        self.assertEqual(len(self.utterances), 1)

    async def test_playback_bleed_does_not_trigger_barge_in(self):
        self.capture.set_mode("continuous")
        self.playback = True
        # RMS ~0.037: above the idle threshold, below the playback threshold.
        await self.feed(tone(amplitude=1200, frames=20))
        self.assertEqual(self.starts, 0)

        # Genuine speech (RMS ~0.122) sustained past the playback trigger.
        await self.feed(tone(amplitude=4000, frames=14))
        self.assertEqual(self.starts, 1)

    async def test_quiet_audio_never_triggers(self):
        self.capture.set_mode("continuous")
        await self.feed(tone(amplitude=400, frames=40))
        self.assertEqual(self.starts, 0)
        self.assertEqual(self.utterances, [])

    async def test_gate_off_ignores_speech(self):
        self.capture.set_mode("off")
        await self.feed(tone(frames=10))
        self.assertEqual(self.starts, 0)
        self.assertEqual(self.utterances, [])

    async def test_ring_buffer_is_bounded(self):
        self.capture._max_buffer_bytes = FRAME * 4
        self.capture.feed_pcm(tone(frames=20))
        with self.capture._lock:
            self.assertEqual(len(self.capture._buffer), FRAME * 4)

    # ------------------------------------------------------------ DC offset
    def test_rms_is_mean_centred(self):
        frame = add_dc_offset(tone(3000), DEVICE_DC)
        self.assertAlmostEqual(AudioCapture._rms(frame, "<", True), 3000 / 32768, places=4)
        # Raw RMS would report the bias as loud audio (~0.21 full scale).
        self.assertGreater(AudioCapture._rms(frame, "<", False), 0.20)

    def test_dc_offset_helper(self):
        frame = add_dc_offset(silence(), DEVICE_DC)
        self.assertAlmostEqual(AudioCapture._dc_offset(frame, "<"), DEVICE_DC, delta=1)

    def test_big_endian_frames_decode_correctly(self):
        values = [DEVICE_DC] * (FRAME // 2)
        be_frame = struct.pack(">" + "h" * len(values), *values)
        self.assertAlmostEqual(AudioCapture._dc_offset(be_frame, ">"), DEVICE_DC, delta=1)
        # The same bytes read little-endian are a different (negative) bias.
        self.assertGreater(abs(AudioCapture._dc_offset(be_frame, "<") - DEVICE_DC), 1000)

    async def test_constant_dc_bias_never_triggers_speech(self):
        self.capture.set_mode("continuous")
        await self.feed(add_dc_offset(silence(frames=40), DEVICE_DC))
        self.assertEqual(self.starts, 0)
        self.assertEqual(self.utterances, [])

    async def test_dc_biased_speech_still_triggers(self):
        self.capture.set_mode("continuous")
        await self.feed(add_dc_offset(tone(4000, frames=5), DEVICE_DC))
        self.assertEqual(self.starts, 1)
        self.assertAlmostEqual(self.capture._last_rms, 4000 / 32768, places=4)

    async def test_dc_removal_disabled_measures_raw_rms(self):
        # Documents the old behaviour the fix replaces: a silent, DC-biased
        # frame looked like speech.
        self.capture.config.dc_removal = False
        self.capture.set_mode("continuous")
        await self.feed(add_dc_offset(silence(frames=5), DEVICE_DC))
        self.assertEqual(self.starts, 1)

    async def test_calibration_ignores_device_dc_bias(self):
        self.capture._proc = object()  # calibration only runs for live capture
        self.capture.set_mode("continuous")
        for _ in range(50):
            await self.feed(add_dc_offset(silence(), DEVICE_DC))
        self.assertTrue(self.capture._calibrated)
        self.assertLess(self.capture.config.speech_on_rms, 0.10)
        self.assertEqual(self.starts, 0)

        await self.feed(add_dc_offset(tone(4000, frames=5), DEVICE_DC))
        self.assertEqual(self.starts, 1)
        self.capture._proc = None


if __name__ == "__main__":
    unittest.main()
