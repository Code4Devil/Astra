"""
Continuous microphone capture for Astra Voice Mode 2.0.

One capture owner for the whole daemon: a single ``pw-record``/``arecord``
subprocess streams raw 16 kHz mono PCM into a ring buffer, which an async
frame reader drains at 20 ms granularity. Voice activity detection runs on
those frames with a rolling pre-roll buffer, so speech onset is never lost and
capture never stops while the LLM or TTS is busy.

Consumers (push-to-talk and Full Astra Mode) only open and close a gate; they
never spawn their own recorder. That makes it impossible for two microphone
capture loops to compete, and lets barge-in detection see the microphone even
while Astra is speaking.
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import struct
import subprocess
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Deque, Optional

logger = logging.getLogger(__name__)


@dataclass
class CaptureConfig:
    """Tuning for microphone capture and voice activity detection."""

    sample_rate: int = 16000
    frame_ms: int = 20
    pre_roll_ms: int = 500
    speech_on_rms: float = 0.03
    speech_off_rms: float = 0.02
    speech_trigger_frames: int = 3
    end_silence_ms: int = 700
    max_utterance_seconds: float = 20.0
    # While Astra is speaking we stay deaf to low-energy speaker bleed: the
    # onset threshold is raised and speech must be sustained for longer.
    playback_rms_multiplier: float = 2.5
    playback_trigger_frames: int = 12
    playback_ignore_ms: int = 250
    # Some capture devices deliver a constant DC bias (this machine's default
    # source sits around 0.21 full scale). Raw RMS then measures the bias, not
    # the voice, so energy is measured on mean-centred (AC) frames.
    dc_removal: bool = True
    # Per-tick VAD diagnostics are noisy; enable with ASTRA_VOICE_FRAME_DEBUG=1
    # or capture.configure(frame_debug=True). DEBUG logging shows them too.
    frame_debug: bool = field(
        default_factory=lambda: os.getenv("ASTRA_VOICE_FRAME_DEBUG", "").strip().lower()
        in ("1", "true", "yes", "on")
    )

    @property
    def frame_bytes(self) -> int:
        return int(self.sample_rate * 2 * self.frame_ms / 1000)


class AudioCapture:
    """Continuous raw-PCM capture with pre-roll and RMS voice activity detection."""

    def __init__(
        self,
        on_speech_start: Optional[Callable[[], Any]] = None,
        on_utterance: Optional[Callable[[bytes, str], Any]] = None,
        on_error: Optional[Callable[[str], Any]] = None,
        is_playback_active: Optional[Callable[[], bool]] = None,
        config: Optional[CaptureConfig] = None,
        command: Optional[list[str]] = None,
    ) -> None:
        self.config = config or CaptureConfig()
        self._on_speech_start = on_speech_start
        self._on_utterance = on_utterance
        self._on_error = on_error
        self._is_playback_active = is_playback_active
        self._command = command
        if command and any("pw-record" in str(c) for c in command):
            self._pcm_endian = ">"
        elif command is None and shutil.which("pw-record"):
            self._pcm_endian = ">"
        else:
            self._pcm_endian = "<"

        self.mode = "off"  # off | ptt | continuous
        self._running = False
        self._proc: Optional[subprocess.Popen] = None
        self._reader: Optional[threading.Thread] = None
        self._task: Optional[asyncio.Task] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._callbacks: set[asyncio.Task] = set()

        # Ring buffer: reader thread appends, async frame reader drains.
        self._lock = threading.Lock()
        self._buffer = bytearray()
        max_bytes = self.config.sample_rate * 2 * (
            int(self.config.max_utterance_seconds) + 3
        )
        self._max_buffer_bytes = max_bytes

        self._pre_roll: Deque[bytes] = deque()
        self._pre_roll_bytes = 0
        self._utterance = bytearray()
        self._speech_active = False
        self._voice_frames = 0
        self._silence_frames = 0
        # Adaptive VAD noise calibration (only active for real capture).
        self._calibrating = False
        self._calibrated = False
        self._calibration_samples: list[float] = []
        self._calibration_dc: list[float] = []
        self._calibration_target = 50  # ~1s at 50 fps
        self._calibration_retries = 0
        self._calibration_max_retries = 5
        self._playback_active = False
        self._playback_since = 0.0
        self._playback_frames = 0
        self._restart_attempts = 0

    # ------------------------------------------------------------------ state
    @property
    def is_running(self) -> bool:
        return self._running

    def set_mode(self, mode: str) -> None:
        """Switches the consumer gate: off, ptt or continuous."""
        if mode not in ("off", "ptt", "continuous"):
            raise ValueError(f"Unknown capture mode: {mode}")
        if mode != self.mode:
            logger.info("voice_event CAPTURE_GATE mode=%s", mode)
        self.mode = mode
        self._reset_utterance()
        if mode == "continuous" and self._proc is not None:
            self._start_calibration()

    def open_gate(self, mode: str = "ptt") -> None:
        self.set_mode(mode)

    def close_gate(self) -> None:
        self.set_mode("off")

    def _start_calibration(self) -> None:
        self._calibrating = True
        self._calibrated = False
        self._calibration_samples = []
        self._calibration_dc = []
        self._calibration_retries = 0
        logger.info("voice_event VAD_CALIBRATION_START target_frames=%d", self._calibration_target)

    def _finish_calibration(self) -> None:
        samples = self._calibration_samples
        if not samples:
            self._calibrating = False
            self._calibrated = True
            return
        ordered = sorted(samples)
        median = ordered[len(ordered) // 2]
        # Detect speech contamination: a frame far above the median.
        contaminated = any(s > max(median * 4.0, 0.05) for s in samples)
        if contaminated and self._calibration_retries < self._calibration_max_retries:
            self._calibration_retries += 1
            self._calibration_samples = []
            logger.info(
                "voice_event VAD_CALIBRATION_SPEECH_DETECTED retry=%d/%d; recalibrating",
                self._calibration_retries,
                self._calibration_max_retries,
            )
            return
        # 95th percentile of ambient RMS.
        idx = int(0.95 * (len(ordered) - 1))
        noise_floor = ordered[idx]
        configured_on = self.config.speech_on_rms
        configured_off = self.config.speech_off_rms
        new_off = max(configured_off, noise_floor * 1.5)
        new_on = max(configured_on, noise_floor * 2.0)
        # Physical sanity cap: RMS cannot exceed 1.0.
        new_off = min(new_off, 0.90)
        new_on = min(new_on, 0.95)
        if new_on <= new_off:
            new_on = min(0.95, new_off + 0.05)
        self.config.speech_off_rms = new_off
        self.config.speech_on_rms = new_on
        self._calibrating = False
        self._calibrated = True
        dc_values = self._calibration_dc
        dc_mean = sum(dc_values) / len(dc_values) if dc_values else 0.0
        logger.info(
            "voice_event VAD_CALIBRATION_DONE samples=%d noise_floor=%.4f speech_off=%.4f speech_on=%.4f dc_offset=%.1f (%.4f fs) dc_removal=%s contaminated=%s retries=%d",
            len(samples),
            noise_floor,
            new_off,
            new_on,
            dc_mean,
            dc_mean / 32768.0,
            self.config.dc_removal,
            contaminated,
            self._calibration_retries,
        )

    def configure(self, **kwargs: Any) -> None:
        for key, value in kwargs.items():
            if hasattr(self.config, key):
                setattr(self.config, key, value)

    # ------------------------------------------------------------- lifecycle
    def _build_command(self) -> Optional[list[str]]:
        if self._command:
            return list(self._command)
        rec_bin = shutil.which("pw-record") or shutil.which("arecord")
        if not rec_bin:
            return None
        rate = str(self.config.sample_rate)
        if "pw-record" in rec_bin:
            return [
                rec_bin,
                "--target",
                "@DEFAULT_AUDIO_SOURCE@",
                "--rate",
                rate,
                "--channels",
                "1",
                "--format",
                "s16",
                "-",
            ]
        return [rec_bin, "-q", "-r", rate, "-c", "1", "-f", "S16_LE", "-t", "raw", "-"]

    def _spawn_process(self) -> bool:
        """Spawns the recorder subprocess and its reader thread."""
        cmd = self._build_command()
        logger.info("voice_event CAPTURE_COMMAND cmd=%s", cmd)
        if not cmd:
            logger.error("voice_event CAPTURE_ERROR reason=no_recorder")
            self._emit_error("no working microphone recorder (pw-record/arecord missing)")
            return False
        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                bufsize=-1,
            )
        except Exception as exc:  # pragma: no cover - device specific
            logger.error("voice_event CAPTURE_ERROR reason=spawn_failed error=%s", exc)
            self._emit_error(f"could not start microphone capture: {exc}")
            return False
        self._proc = proc
        self._reader = threading.Thread(
            target=self._read_stdout, name="astra-mic-reader", daemon=True
        )
        self._reader.start()
        logger.info("voice_event CAPTURE_STARTED pid=%s", proc.pid)
        return True

    async def start(self) -> bool:
        """Starts the capture subprocess and frame loop (idempotent)."""
        if self._running:
            return True
        self._loop = asyncio.get_running_loop()
        self._running = True
        if not self._spawn_process():
            self._running = False
            return False
        self._restart_attempts = 0
        self._task = asyncio.create_task(self._frame_loop(), name="astra-mic-frames")
        return True

    async def stop(self) -> None:
        """Stops the frame loop and reaps the recorder process."""
        if not self._running and self._proc is None:
            return
        self._running = False
        self.mode = "off"
        proc = self._proc
        self._proc = None
        if proc and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=0.5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        reader = self._reader
        self._reader = None
        if reader is not None and reader.is_alive():
            # The terminated recorder closes the pipe, so the reader ends at EOF.
            await asyncio.get_running_loop().run_in_executor(
                None, lambda: reader.join(timeout=1.0)
            )
            if reader.is_alive():
                logger.warning("voice_event CAPTURE_READER_STUCK")
        task = self._task
        self._task = None
        if task is not None and task is not asyncio.current_task():
            if not task.done():
                task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception:
                pass
        self._reset_utterance()
        logger.info("voice_event CAPTURE_STOPPED")

    # --------------------------------------------------------------- capture
    def _read_stdout(self) -> None:
        proc = self._proc
        if proc is None or proc.stdout is None:
            return
        total = 0
        logger.info("voice_event CAPTURE_READER_START")
        while self._running:
            try:
                data = proc.stdout.read1(4096)
            except Exception as exc:
                logger.error("voice_event CAPTURE_READER_ERROR error=%s", exc)
                break
            if not data:
                logger.info("voice_event CAPTURE_READER_EOF total=%d", total)
                break
            total += len(data)
            self.feed_pcm(data)
        logger.info("voice_event CAPTURE_READER_EXIT total=%d", total)

    def feed_pcm(self, data: bytes) -> None:
        """Appends raw PCM into the ring buffer (thread-safe; also testable)."""
        if not data:
            return
        with self._lock:
            self._buffer.extend(data)
            overflow = len(self._buffer) - self._max_buffer_bytes
            if overflow > 0:
                # Keep the newest audio; dropping the oldest prevents unbounded growth.
                del self._buffer[:overflow]

    # ------------------------------------------------------------------- VAD
    async def _frame_loop(self) -> None:
        interval = self.config.frame_ms / 1000.0
        ticks = 0
        while self._running:
            await asyncio.sleep(interval)
            try:
                await self.pump()
            except asyncio.CancelledError:
                break
            except Exception as exc:  # pragma: no cover - defensive
                logger.warning("voice_event CAPTURE_FRAME_ERROR error=%s", exc)

            ticks += 1
            if ticks % 50 == 0 and (
                self.config.frame_debug or logger.isEnabledFor(logging.DEBUG)
            ):
                # Noisy per-tick state: opt-in only (ASTRA_VOICE_FRAME_DEBUG=1).
                logger.log(
                    logging.INFO if self.config.frame_debug else logging.DEBUG,
                    "voice_event CAPTURE_TICK mode=%s running=%s buffer=%d speech_active=%s utterance_bytes=%d silence_ms=%d last_rms=%.4f",
                    self.mode,
                    self._running,
                    len(self._buffer),
                    self._speech_active,
                    len(self._utterance),
                    self._silence_frames * self.config.frame_ms,
                    getattr(self, "_last_rms", 0.0),
                )
            # Device recovery: if the recorder died while a consumer is active,
            # respawn it with a bounded backoff instead of going silent forever.
            if ticks % 25 == 0 and self._proc is not None and self._proc.poll() is not None:
                await self._recover_process()

    async def _recover_process(self) -> None:
        self._proc = None
        if not self._running or self.mode == "off":
            return
        self._restart_attempts += 1
        if self._restart_attempts > 5:
            logger.error("voice_event CAPTURE_RECOVERY_FAILED attempts=%d", self._restart_attempts)
            self._emit_error("microphone capture kept failing; giving up until restart")
            self._running = False
            return
        delay = min(0.5 * self._restart_attempts, 3.0)
        await asyncio.sleep(delay)
        if not self._running:
            return
        logger.warning(
            "voice_event CAPTURE_RECOVERY attempt=%d", self._restart_attempts
        )
        if self._spawn_process():
            self._restart_attempts = 0

    async def pump(self) -> None:
        """Drains complete frames from the ring buffer and runs the VAD."""
        frame_bytes = self.config.frame_bytes
        while True:
            with self._lock:
                if len(self._buffer) < frame_bytes:
                    break
                frame = bytes(self._buffer[:frame_bytes])
                del self._buffer[:frame_bytes]
            self._process_frame(frame)

    def _process_frame(self, frame: bytes) -> None:
        if self.mode == "off":
            self._push_pre_roll(frame)
            return

        playback = self._playback_state()
        if playback:
            self._playback_frames += 1
        in_ignore_window = playback and (
            self._playback_frames * self.config.frame_ms < self.config.playback_ignore_ms
        )
        rms = self._rms(frame, self._pcm_endian, self.config.dc_removal)
        self._last_rms = rms

        # Lazy calibration start for real capture.
        if (
            self.mode == "continuous"
            and self._proc is not None
            and not self._calibrating
            and not self._calibrated
        ):
            self._start_calibration()

        if self._calibrating:
            self._calibration_samples.append(rms)
            self._calibration_dc.append(self._dc_offset(frame, self._pcm_endian))
            self._push_pre_roll(frame)
            if len(self._calibration_samples) >= self._calibration_target:
                self._finish_calibration()
            return

        on_threshold = self.config.speech_on_rms
        trigger_frames = self.config.speech_trigger_frames
        if playback:
            on_threshold *= self.config.playback_rms_multiplier
            trigger_frames = self.config.playback_trigger_frames

        if not self._speech_active:
            self._push_pre_roll(frame)
            if in_ignore_window:
                self._voice_frames = 0
                return
            if rms >= on_threshold:
                self._voice_frames += 1
            else:
                self._voice_frames = 0
            if self._voice_frames >= trigger_frames:
                self._begin_utterance()
            return

        # Inside an utterance: keep every frame, count trailing silence.
        self._utterance.extend(frame)
        if rms >= self.config.speech_off_rms:
            self._silence_frames = 0
        else:
            self._silence_frames += 1

        if self.mode == "ptt":
            if len(self._utterance) >= self._max_buffer_bytes:
                self._emit_utterance("ptt")
            return

        silence_ms = self._silence_frames * self.config.frame_ms
        too_long = len(self._utterance) >= int(
            self.config.max_utterance_seconds * self.config.sample_rate * 2
        )
        if silence_ms >= self.config.end_silence_ms or too_long:
            logger.info(
                "voice_event FULL_ASTRA_END_OF_SPEECH reason=%s silence_ms=%d utterance_bytes=%d",
                "max_utterance" if too_long else "silence",
                silence_ms,
                len(self._utterance),
            )
            self._emit_utterance("full_astra")

    def _begin_utterance(self) -> None:
        self._speech_active = True
        self._silence_frames = 0
        self._voice_frames = 0
        self._utterance = bytearray()
        for chunk in self._pre_roll:
            self._utterance.extend(chunk)
        self._pre_roll.clear()
        self._pre_roll_bytes = 0
        logger.info("voice_event USER_SPEECH_STARTED mode=%s", self.mode)
        self._schedule(self._on_speech_start)

    def _emit_utterance(self, source: str) -> None:
        data = bytes(self._utterance)
        had_voice = self._speech_active
        self._reset_utterance()
        if not data or not had_voice:
            return
        logger.info(
            "voice_event USER_SPEECH_ENDED source=%s bytes=%d", source, len(data)
        )
        self._schedule(lambda: self._on_utterance(data, source) if self._on_utterance else None)

    def flush_utterance(self) -> bytes:
        """Ends the current push-to-talk utterance and returns its PCM."""
        if not self._utterance and self._pre_roll:
            joined = b"".join(self._pre_roll)
            if self._has_voice(joined):
                self._utterance = bytearray(joined)
        data = bytes(self._utterance)
        had_voice = self._speech_active or bool(data)
        self._reset_utterance()
        if data and had_voice:
            logger.info("voice_event USER_SPEECH_ENDED source=ptt bytes=%d", len(data))
            self._schedule(lambda: self._on_utterance(data, "ptt") if self._on_utterance else None)
        return data

    def _reset_utterance(self) -> None:
        self._utterance = bytearray()
        self._speech_active = False
        self._voice_frames = 0
        self._silence_frames = 0

    def _push_pre_roll(self, frame: bytes) -> None:
        self._pre_roll.append(frame)
        self._pre_roll_bytes += len(frame)
        max_bytes = int(
            self.config.sample_rate * 2 * self.config.pre_roll_ms / 1000
        )
        while self._pre_roll_bytes > max_bytes and self._pre_roll:
            self._pre_roll_bytes -= len(self._pre_roll.popleft())

    def _has_voice(self, data: bytes) -> bool:
        frame_bytes = self.config.frame_bytes
        return any(
            self._rms(data[i : i + frame_bytes], self._pcm_endian, self.config.dc_removal)
            >= self.config.speech_on_rms
            for i in range(0, len(data) - frame_bytes + 1, frame_bytes)
        )

    def _playback_state(self) -> bool:
        active = False
        if self._is_playback_active is not None:
            try:
                active = bool(self._is_playback_active())
            except Exception:
                active = False
        if active and not self._playback_active:
            self._playback_since = time.monotonic()
            self._playback_frames = 0
        if not active:
            self._playback_frames = 0
        self._playback_active = active
        return active

    @staticmethod
    def _rms(raw: bytes, endian: str = "<", dc_removal: bool = True) -> float:
        """Frame energy in 0..1, mean-centred by default (AC RMS).

        With ``dc_removal`` every sample has the frame mean subtracted first, so
        a constant device bias does not masquerade as loud audio.
        """
        samples = len(raw) // 2
        if samples <= 0:
            return 0.0
        values = [s for (s,) in struct.iter_unpack(endian + "h", raw[: samples * 2])]
        mean = sum(values) / samples if dc_removal else 0.0
        total = 0.0
        for sample in values:
            delta = sample - mean
            total += delta * delta
        return ((total / samples) ** 0.5) / 32768.0

    @staticmethod
    def _dc_offset(raw: bytes, endian: str = "<") -> float:
        """Mean sample value (device bias) in raw sample units (diagnostics)."""
        samples = len(raw) // 2
        if samples <= 0:
            return 0.0
        total = 0
        for (sample,) in struct.iter_unpack(endian + "h", raw[: samples * 2]):
            total += sample
        return total / samples

    # ------------------------------------------------------------- callbacks
    def _schedule(self, factory: Optional[Callable[[], Any]]) -> None:
        if factory is None:
            return
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        try:
            coro = factory()
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("voice_event CAPTURE_CALLBACK_ERROR error=%s", exc)
            return
        if coro is None:
            return
        if asyncio.iscoroutine(coro):
            task = loop.create_task(coro)
            self._callbacks.add(task)
            task.add_done_callback(self._callbacks.discard)

    async def wait_for_callbacks(self) -> None:
        """Awaits scheduled VAD callbacks (used by tests)."""
        while self._callbacks:
            pending = list(self._callbacks)
            await asyncio.gather(*pending, return_exceptions=True)

    def _emit_error(self, message: str) -> None:
        logger.error("voice_event CAPTURE_ERROR reason=%s", message)
        self._schedule(lambda: self._on_error(message) if self._on_error else None)


def make_test_tone(amplitude: int = 4000, frames: int = 10, frame_bytes: int = 640) -> bytes:
    """Builds a synthetic alternating (AC) tone whose RMS equals ``amplitude``.

    Alternating +/- samples matter: a constant value is pure DC and now measures
    as silence once the frame mean is removed.
    """
    peak = max(-32768, min(32767, amplitude))
    count = frame_bytes // 2
    values = [peak if i % 2 == 0 else -peak for i in range(count)]
    frame = struct.pack("<" + "h" * count, *values)
    return frame * frames


def add_dc_offset(pcm: bytes, dc: int) -> bytes:
    """Adds a constant bias to 16-bit little-endian PCM (device DC simulation)."""
    samples = len(pcm) // 2
    values = [max(-32768, min(32767, s + dc)) for (s,) in struct.iter_unpack("<h", pcm[: samples * 2])]
    return struct.pack("<" + "h" * len(values), *values)
