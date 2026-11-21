"""
Voice perception input module (STT Abstraction).
Perception layer passes recognized voice inputs to the Brain.
Perception NEVER invokes Capabilities directly.
"""

import importlib.util
import io
import os
from pathlib import Path
from typing import Any, Optional

from astra.config.config import get_config
from astra.utils.logging import setup_logger

logger = setup_logger("astra.perception.voice")


class STTUnavailableError(RuntimeError):
    """Raised when no speech-to-text engine is configured or reachable."""


class VoicePerception:
    """
    STT abstraction for processing voice inputs into recognized text strings.

    An ``stt_engine`` must expose ``transcribe(audio_data: bytes) -> str``.
    Use :class:`LocalWhisperSTT` for offline transcription or
    :class:`CloudWhisperSTT` for the cloud Whisper backend.
    """

    def __init__(self, stt_engine: Optional[Any] = None):
        self.stt_engine = stt_engine

    def process_audio(self, audio_data: bytes) -> str:
        """Converts raw audio bytes into recognized text."""
        logger.info(f"Processing audio input ({len(audio_data)} bytes)...")
        if not audio_data:
            raise STTUnavailableError("Empty audio payload received.")
        if not self.stt_engine:
            raise STTUnavailableError(
                "No speech-to-text engine configured. Install the offline engine "
                "(`uv pip install faster-whisper`) or set a Groq/OpenAI API key "
                "(via the LLM pill in the UI) to enable voice input."
            )
        return self.stt_engine.transcribe(audio_data)


class LocalWhisperSTT:
    """
    Fully offline speech-to-text backed by faster-whisper (CTranslate2).

    Browser recordings (WebM/Opus) are decoded in-memory via PyAV; no ffmpeg
    subprocess or temporary files are required.
    """

    def __init__(
        self,
        model_size: Optional[str] = None,
        device: Optional[str] = None,
        compute_type: Optional[str] = None,
        download_root: Optional[str] = None,
    ):
        self.model_size = model_size or os.getenv("ASTRA_STT_MODEL", "base")
        self.device = device or os.getenv("ASTRA_STT_DEVICE", "cpu")
        self.compute_type = compute_type or os.getenv("ASTRA_STT_COMPUTE_TYPE", "int8")
        self.download_root = download_root or str(get_config().data_dir / "whisper_models")
        self._model: Optional[Any] = None

    @property
    def name(self) -> str:
        return f"local-whisper:{self.model_size}"

    @staticmethod
    def is_available() -> bool:
        """True when the faster-whisper package is importable (no model load yet)."""
        try:
            return importlib.util.find_spec("faster_whisper") is not None
        except (ImportError, ValueError):
            return False

    def _ensure_model(self) -> Any:
        """Loads the Whisper model once, prioritizing cached local snapshot."""
        if self._model is None:
            from faster_whisper import WhisperModel

            # Check if Systran faster-whisper model is already cached on disk
            cache_snapshots = list(Path.home().glob(f".cache/huggingface/hub/models--Systran--faster-whisper-{self.model_size}/snapshots/*"))
            if cache_snapshots and cache_snapshots[0].exists():
                model_source = str(cache_snapshots[0])
                logger.info(f"Loading local cached Whisper snapshot from: {model_source}")
                self._model = WhisperModel(
                    model_source,
                    device=self.device,
                    compute_type=self.compute_type,
                )
            else:
                Path(self.download_root).mkdir(parents=True, exist_ok=True)
                logger.info(
                    f"Loading local Whisper model '{self.model_size}' "
                    f"(device={self.device}, compute_type={self.compute_type})..."
                )
                self._model = WhisperModel(
                    self.model_size,
                    device=self.device,
                    compute_type=self.compute_type,
                    download_root=self.download_root,
                )
            logger.info("Local Whisper model ready.")
        return self._model

    def warmup(self) -> None:
        """Pre-loads/downloads the model so the first voice command is fast."""
        self._ensure_model()

    def transcribe(self, audio_data: bytes) -> str:
        if not audio_data:
            raise STTUnavailableError("Empty audio payload received.")
        try:
            model = self._ensure_model()
            # Push-to-Talk audio is physically key-gated; vad_filter=False ensures short words like 'hello' are never dropped
            segments, _info = model.transcribe(
                io.BytesIO(audio_data),
                beam_size=1,
                vad_filter=False,
                language="en",
            )
            transcript = " ".join(segment.text.strip() for segment in segments).strip()
            if not transcript:
                segments, _info = model.transcribe(
                    io.BytesIO(audio_data),
                    beam_size=1,
                    vad_filter=False,
                )
                transcript = " ".join(segment.text.strip() for segment in segments).strip()
            return transcript
        except STTUnavailableError:
            raise
        except Exception as e:
            logger.error(f"Local Whisper transcription failed: {e}")
            raise STTUnavailableError(f"Local Whisper transcription failed: {e}") from e


class CloudWhisperSTT:
    """
    Speech-to-text engine backed by a cloud Whisper transcription API
    (Groq or OpenAI), using the same API key Astra already uses for chat.
    """

    def __init__(self, llm_client: Any):
        self.llm_client = llm_client

    @property
    def name(self) -> str:
        provider = getattr(self.llm_client, "provider", "cloud")
        return f"cloud-whisper:{provider}"

    def is_available(self) -> bool:
        return bool(getattr(self.llm_client, "supports_transcription", False))

    def transcribe(self, audio_data: bytes) -> str:
        return self.llm_client.transcribe_audio(audio_data)


def build_default_stt_engine(llm_client: Any) -> Optional[Any]:
    """
    Selects the best available STT engine for this machine.

    Prefers the offline faster-whisper engine; falls back to cloud Whisper when
    an API key is configured. Returns None when neither is available.
    """
    if LocalWhisperSTT.is_available():
        engine = LocalWhisperSTT()
        logger.info(f"Voice input enabled via offline engine '{engine.name}'.")
        return engine

    cloud = CloudWhisperSTT(llm_client)
    if cloud.is_available():
        logger.info(f"Voice input enabled via '{cloud.name}'.")
        return cloud

    logger.warning(
        "Voice input disabled: faster-whisper is not installed and no "
        "Groq/OpenAI API key is configured."
    )
    return None
