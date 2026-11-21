# Astra 2.0 — Voice Architecture & Pipeline

## 1. End-to-End Pipeline Overview

Astra 2.0 implements a **100% offline, privacy-first, low-latency neural voice pipeline**. All audio capture, speech recognition, voice activity detection, and speech synthesis run locally on the user's Linux machine, eliminating cloud latency and third-party audio recording eavesdropping.

```
┌────────────────────────────────────────────────────────┐
│                   PIPEWIRE AUDIO GRAPH                 │
└───────────┬────────────────────────────────┬───────────┘
            │ Microphone Stream              ▲ Playback Stream
            ▼                                │
┌───────────────────────┐        ┌───────────┴───────────┐
│   AUDIO INGESTION     │        │      AUDIO SINK       │
│ • Push-to-Talk (R-Ctrl│        │ • PipeWire (pw-play)  │
│ • Silero VAD Endpoint │        │ • Direct PCM stream   │
└───────────┬───────────┘        └───────────▲───────────┘
            │ Clean Audio                    │ Native Audio Buffer
            ▼                                │
┌───────────────────────┐        ┌───────────┴───────────┐
│  SPEECH-TO-TEXT (STT) │        │ TEXT-TO-SPEECH (TTS)  │
│ • faster-whisper      │        │ • Piper Neural TTS    │
│ • CTranslate2 (int8)  │        │ • ONNX Runtime        │
│ • In-Memory PyAV      │        │ • Disk Audio Cache    │
└───────────┬───────────┘        └───────────▲───────────┘
            │ Transcript                     │ Text Stream
            ▼                                │
┌────────────────────────────────────────────┴───────────┐
│             BRAIN & CONVERSATIONAL REASONING           │
└────────────────────────────────────────────────────────┘
```

---

## 2. Audio Capture & Ingestion (PipeWire)

### 2.1 Hardware Capture
* **Native Tool:** Ingestion leverages PipeWire's `pw-record` targeting `@DEFAULT_AUDIO_SOURCE@`:
  `pw-record --rate 16000 --channels 1 --format s16 <pipe_or_buffer>`
* **Parameters:** Single-channel (mono), 16,000 Hz sample rate, 16-bit linear PCM. This format matches the native expectation of both Silero VAD and Whisper, requiring zero runtime resampling overhead.

### 2.2 Activation Modes
1. **Push-to-Talk (PTT - Default):** Holding `Right Ctrl` (`Control_R` / `code:105`) starts recording immediately. Key release terminates recording and dispatches the in-memory buffer to STT. Hardware key-repeat is protected by an idempotency guard.
2. **Voice Activity Detection (VAD Mode):** Uses **Silero VAD** (a fast, lightweight 1.5MB ONNX model). Evaluates 30ms audio chunks in RAM; speech onset is detected within **30 ms**, and trailing silence triggers automatic endpointing after **350 ms** of quiet.

---

## 3. Speech-to-Text: `faster-whisper`

### 3.1 Model Architecture & Optimization
* **Engine:** `faster-whisper` powered by **CTranslate2**.
* **Quantization:** `int8` weight quantization on CPU (AVX2/AVX-512) or float16 on supported GPUs.
* **Model Size:** `base.en` (74M parameters) as default for sub-400ms turnaround; optional `small.en` (244M parameters) for noisy environments.
* **In-Memory Decoding:** Audio buffers recorded from the browser or PipeWire are decoded directly in memory using `PyAV` (`av.open(io.BytesIO(...))`). No temporary `.wav` files are written to physical disk.

---

## 4. Text-to-Speech: Piper Neural Engine

Astra 2.0 completely replaces the v1 `edge-tts` cloud scraper with **Piper**, a fast, local neural text-to-speech system running on ONNX Runtime.

### 4.1 Voice Models & Quality
* **Model:** `en_US-lessac-medium` or `en_US-amy-medium` (ONNX format).
* **Footprint:** ~60MB on disk, uses under 80MB RAM during synthesis.
* **Performance:** Real-Time Factor (RTF) of **0.15** on standard modern CPUs (synthesizes 10 seconds of speech in 1.5 seconds).
* **Storage Location:** Voice models are cached in `$XDG_DATA_HOME/astra/voices/`.

### 4.2 Text Normalization for Natural Speech
Before passing text to Piper, the speech pre-processor strips markdown formatting, emojis, raw URLs, and code blocks:
```python
import re

def clean_for_speech(raw_text: str) -> str:
    # Replace markdown code blocks with spoken summary
    text = re.sub(r"```[\s\S]*?```", "Code block omitted.", raw_text)
    # Strip inline backticks and symbols
    text = re.sub(r"`([^`]+)`", r"\1", text)
    text = re.sub(r"[◈•*#~_◆⌥➤]", " ", text)
    # Strip markdown hyperlinks: [text](url) -> text
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    # Replace URLs with "link"
    text = re.sub(r"https?://\S+", "link", text)
    return re.sub(r"\s+", " ", text).strip()
```

### 4.3 Disk Audio Caching
Synthesized audio chunks are cached by a SHA-256 hash of `voice:cleaned_text` in `$XDG_CACHE_HOME/astra/tts_cache/`. Frequently spoken system acknowledgments (*"Ready to serve"*, *"Done"*, *"Task completed"*) are played instantly from cache with **zero synthesis latency**.

---

## 5. Duplex Conversation & Instant Barge-In

A critical requirement for natural voice interaction is **interruptibility (Barge-In)**:

```
[Piper TTS Playing Audio to Speakers]
                 │
                 ▼
[User Depresses Push-to-Talk OR VAD Detects Speech]
                 │
                 ▼
[Voice Engine Emits: VoiceInputReceived (Priority: HIGH)]
                 │
                 ├── 1. Send SIGTERM to active pw-play / playerctl
                 │
                 ├── 2. Flush pending audio output queues
                 │
                 ├── 3. Cancel active TTS synthesis task in background
                 │
                 ▼
[Microphone Ingestion Takes Audio Priority (Audio Sink Free)]
```

This prevents the jarring experience of the assistant continuing to speak over the user while the user is attempting to issue a new correction or query.
