"""
Asynchronous HTTP, SSE, and Event Streaming server for Astra Personal AI Operating Runtime.
Built with pure asyncio to ensure 100% portability without external dependencies.
Serves the futuristic Text-Eye Web UI and powers real-time bidirectional communication.
"""

import asyncio
from datetime import datetime, timezone
import json
import mimetypes
import os
from pathlib import Path
import shutil
import signal
import subprocess
from typing import Any, Dict, Optional
import urllib.parse

from astra import __version__
from astra.brain.llm import LLMUnavailableError, get_llm_client
from astra.communication.event_bus import AsyncEventBus, Event, EventType, get_event_bus
from astra.config.config import get_config, save_api_key
from astra.perception.voice import STTUnavailableError, VoicePerception, build_default_stt_engine
from astra.runtime.async_engine import AsyncAstraEngine
from astra.utils.logging import setup_logger
from astra.voice.tts import TTSEngine, clean_text_for_speech

logger = setup_logger("astra.communication.server")


class AsyncGUIServer:
    """
    Pure asyncio HTTP & SSE communication server for Astra.
    Serves static frontend assets and provides real-time event streaming.
    """

    def __init__(
        self,
        host: Optional[str] = None,
        port: Optional[int] = None,
        static_dir: Optional[Path] = None,
        engine: Optional[AsyncAstraEngine] = None
    ) -> None:
        config = get_config()
        self.host = host or config.ui_host
        self.port = config.ui_port if port is None else port
        self.event_bus = get_event_bus()
        self.engine = engine or AsyncAstraEngine(event_bus=self.event_bus)
        self.llm_client = get_llm_client()
        # Voice input: offline faster-whisper when installed, else cloud Whisper with the Brain's API key.
        self.voice_perception = VoicePerception(build_default_stt_engine(self.llm_client))
        self.tts_engine = TTSEngine()

        if static_dir:
            self.static_dir = static_dir
        else:
            self.static_dir = Path(__file__).parent / "static"

        self.server: Optional[asyncio.Server] = None
        self._is_running = False
        self._last_hotkey_counter = 0
        self._recording_proc: Optional[subprocess.Popen] = None
        self._current_mode: str = "command"

    async def start(self) -> None:
        """Starts the async server."""
        self.server = await asyncio.start_server(
            self.handle_client,
            self.host,
            self.port
        )
        self._is_running = True
        logger.info(f"Astra GUI & Communication Server listening on http://{self.host}:{self.port}")

    async def stop(self) -> None:
        """Stops the async server."""
        if self.server:
            self.server.close()
            await self.server.wait_closed()
            self._is_running = False
            logger.info("Astra GUI Server stopped.")

    async def handle_client(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter
    ) -> None:
        """Handles an incoming HTTP connection."""
        try:
            line = await reader.readline()
            if not line:
                writer.close()
                await writer.wait_closed()
                return

            request_line = line.decode("utf-8", errors="replace").strip()
            parts = request_line.split()
            if len(parts) < 2:
                writer.close()
                await writer.wait_closed()
                return

            method, raw_path = parts[0], parts[1]
            parsed_url = urllib.parse.urlparse(raw_path)
            path = parsed_url.path
            query = parsed_url.query

            # Read headers
            headers: Dict[str, str] = {}
            while True:
                header_line = await reader.readline()
                if not header_line or header_line == b"\r\n":
                    break
                h_str = header_line.decode("utf-8", errors="replace").strip()
                if ":" in h_str:
                    k, v = h_str.split(":", 1)
                    headers[k.strip().lower()] = v.strip()

            # Read body if Content-Length present
            body = b""
            content_length = int(headers.get("content-length", 0))
            if content_length > 0:
                body = await reader.readexactly(content_length)

            # Route request
            if path == "/api/events":
                await self._handle_sse(writer)
                return

            response_bytes = await self._route_http(method, path, headers, body, query)
            writer.write(response_bytes)
            await writer.drain()

        except Exception as e:
            logger.debug(f"Connection handling error: {e}")
        finally:
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass

    async def _handle_sse(self, writer: asyncio.StreamWriter) -> None:
        """Handles Server-Sent Events (SSE) for real-time frontend streaming."""
        sse_headers = (
            "HTTP/1.1 200 OK\r\n"
            "Content-Type: text/event-stream\r\n"
            "Cache-Control: no-cache, no-transform\r\n"
            "Connection: keep-alive\r\n"
            "Access-Control-Allow-Origin: *\r\n\r\n"
        )
        writer.write(sse_headers.encode("utf-8"))
        await writer.drain()

        # Send initial connect event
        connect_event = {
            "type": "connect",
            "message": "Connected to Astra Async Event Stream",
            "time": datetime.now(timezone.utc).isoformat()
        }
        writer.write(f"data: {json.dumps(connect_event)}\n\n".encode("utf-8"))
        await writer.drain()

        try:
            async for event in self.event_bus.subscribe_stream():
                payload = f"data: {json.dumps(event.to_dict())}\n\n"
                writer.write(payload.encode("utf-8"))
                await writer.drain()
        except (asyncio.CancelledError, ConnectionResetError, BrokenPipeError):
            pass
        finally:
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass

    async def _route_http(
        self,
        method: str,
        path: str,
        headers: Dict[str, str],
        body: bytes,
        query: str = ""
    ) -> bytes:
        """Routes REST API calls and static file requests."""
        # 1. API: GET /api/status
        if path == "/api/status" and method == "GET":
            config = get_config()
            llm_online = await self.llm_client.is_available_async()
            caps = list(self.engine.capability_registry.list_all().keys())
            data = {
                "version": __version__,
                "environment": config.environment,
                "default_model": config.default_model,
                "llm_online": llm_online,
                "llm_model": self.llm_client.default_model,
                "llm_provider": self.llm_client.provider,
                "voice_input": self.voice_perception.stt_engine is not None,
                "capabilities": caps,
                "status": "operational"
            }
            return self._json_response(data)

        # 2. API: POST /api/run
        if path == "/api/run" and method == "POST":
            try:
                payload = json.loads(body.decode("utf-8")) if body else {}
                query = payload.get("query") or payload.get("text") or payload.get("input") or payload.get("prompt") or ""
                if not query:
                    return self._json_response({"error": "Empty query"}, status=400)

                # Fire task asynchronously in background or await
                # For responsiveness we run it and return the plan/result
                result = await self.engine.execute_request_async(query)
                ai_resp = result.get("ai_response", "")
                result["response"] = ai_resp
                result["result"] = ai_resp
                result["message"] = ai_resp
                return self._json_response(result)
            except Exception as e:
                logger.error(f"Error processing /api/run: {e}")
                return self._json_response({"error": str(e)}, status=500)

        # 2a. API: POST /api/overlay/reply (Broadcast message to companion overlay)
        if path == "/api/overlay/reply" and method == "POST":
            try:
                payload = json.loads(body.decode("utf-8")) if body else {}
                text = payload.get("text") or payload.get("response") or payload.get("message") or ""
                duration = float(payload.get("duration", 0))
                evt_data = {
                    "action": "reply",
                    "response": text,
                    "duration": duration,
                    "timestamp": datetime.now(timezone.utc).isoformat()
                }
                await self.event_bus.publish(Event(event_type=EventType.VOICE_STATE, data=evt_data))
                return self._json_response({"status": "ok", "delivered": text})
            except Exception as e:
                return self._json_response({"error": str(e)}, status=400)

        # 2b. API: POST /api/mode (Synchronize active companion mode)
        if path == "/api/mode" and method == "POST":
            try:
                payload = json.loads(body.decode("utf-8")) if body else {}
                self._current_mode = payload.get("mode", "command")
                return self._json_response({"status": "ok", "mode": self._current_mode})
            except Exception as e:
                return self._json_response({"error": str(e)}, status=400)

        # 2b. API: POST /api/stt (raw audio body -> Whisper transcript)
        if path == "/api/stt" and method == "POST":
            if not body:
                return self._json_response({"error": "Empty audio payload"}, status=400)
            loop = asyncio.get_running_loop()
            try:
                transcript = await loop.run_in_executor(
                    None, lambda: self.voice_perception.process_audio(body)
                )
            except (STTUnavailableError, LLMUnavailableError) as e:
                logger.warning(f"Voice transcription unavailable: {e}")
                return self._json_response({"error": str(e)}, status=503)
            except Exception as e:
                logger.error(f"Voice transcription failed: {e}")
                return self._json_response({"error": f"Transcription failed: {e}"}, status=500)

            transcript = (transcript or "").strip()
            if not transcript:
                return self._json_response({"error": "No speech detected in audio"}, status=422)
            return self._json_response({"transcript": transcript})

        # 2c. API: GET /api/system/active_window (Hyprland window context)
        if path == "/api/system/active_window" and method == "GET":
            loop = asyncio.get_running_loop()
            def _get_active():
                try:
                    res = subprocess.run(["hyprctl", "activewindow", "-j"], capture_output=True, text=True, check=False)
                    if res.returncode == 0 and res.stdout.strip():
                        return json.loads(res.stdout)
                except Exception:
                    pass
                return {"status": "ok", "desktop": os.getenv("XDG_CURRENT_DESKTOP", "Linux")}
            data = await loop.run_in_executor(None, _get_active)
            return self._json_response(data)

        # 2d. API: POST /api/hotkey/f12 or /api/hotkey/right_ctrl (Push-to-Talk / Voice Command Hotkey)
        if path in ("/api/hotkey/f12", "/api/hotkey/right_ctrl") and method in ("POST", "GET"):
            params = urllib.parse.parse_qs(query)
            state = params.get("state", ["toggle"])[0]
            self._last_hotkey_counter += 1

            if state == "down":
                # If already recording, ignore duplicate down signals from hardware key-repeat
                if self._recording_proc and self._recording_proc.poll() is None:
                    return self._json_response({"status": "already_recording", "mode": self._current_mode})

                # Start native PipeWire microphone recording
                mic_file = "/tmp/astra_mic.wav"
                try:
                    Path(mic_file).unlink(missing_ok=True)
                except Exception:
                    pass

                rec_bin = shutil.which("pw-record") or shutil.which("arecord")
                if rec_bin and "pw-record" in rec_bin:
                    self._recording_proc = subprocess.Popen(
                        [
                            rec_bin,
                            "--target", "@DEFAULT_AUDIO_SOURCE@",
                            "--rate", "16000",
                            "--channels", "1",
                            "--format", "s16",
                            mic_file
                        ],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL
                    )
                elif rec_bin:
                    self._recording_proc = subprocess.Popen(
                        [rec_bin, "-q", "-r", "16000", "-c", "1", "-f", "S16_LE", "-t", "wav", mic_file],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL
                    )

                evt_data = {
                    "action": "listening_start",
                    "state": "down",
                    "mode": self._current_mode,
                    "count": self._last_hotkey_counter,
                    "timestamp": datetime.now(timezone.utc).isoformat()
                }
                await self.event_bus.publish(Event(event_type=EventType.VOICE_STATE, data=evt_data))
                return self._json_response({"status": "recording_started", "mode": self._current_mode})

            elif state == "up":
                # Stop native PipeWire recording
                proc = self._recording_proc
                self._recording_proc = None
                if proc and proc.poll() is None:
                    try:
                        proc.send_signal(signal.SIGINT)
                        loop = asyncio.get_running_loop()
                        await loop.run_in_executor(None, lambda: proc.wait(timeout=0.6))
                    except Exception:
                        try:
                            proc.terminate()
                        except Exception:
                            pass

                evt_data = {
                    "action": "listening_stop",
                    "state": "up",
                    "mode": self._current_mode,
                    "count": self._last_hotkey_counter,
                    "timestamp": datetime.now(timezone.utc).isoformat()
                }
                await self.event_bus.publish(Event(event_type=EventType.VOICE_STATE, data=evt_data))

                # Process recorded audio in background
                asyncio.create_task(self._handle_ptt_audio())
                return self._json_response({"status": "recording_stopped", "mode": self._current_mode})

            else:
                # Toggle mode
                evt_data = {
                    "action": "hotkey",
                    "key": "Control_R",
                    "mode": self._current_mode,
                    "count": self._last_hotkey_counter,
                    "timestamp": datetime.now(timezone.utc).isoformat()
                }
                await self.event_bus.publish(Event(event_type=EventType.VOICE_STATE, data=evt_data))
                return self._json_response({"status": "ok", "hotkey": "Control_R", "count": self._last_hotkey_counter})

        # 2e. API: GET /api/hotkey/poll (Instant fallback poller for hotkeys)
        if path == "/api/hotkey/poll" and method == "GET":
            return self._json_response({"hotkey": "Control_R", "count": self._last_hotkey_counter})

        # 2f. API: POST /api/action/type_text (Dictate/type words directly into active open app)
        if path == "/api/action/type_text" and method == "POST":
            try:
                payload = json.loads(body.decode("utf-8")) if body else {}
                text_to_type = payload.get("text", "")
                if not text_to_type:
                    return self._json_response({"error": "Empty text to type"}, status=400)
                loop = asyncio.get_running_loop()
                def _type_into_window():
                    astra_bin = Path(__file__).resolve().parent.parent.parent.parent / "bin" / "wtype"
                    wtype_bin = str(astra_bin) if astra_bin.exists() else "wtype"
                    # wtype writes directly to the active Wayland window keystroke by keystroke
                    res = subprocess.run([wtype_bin, "-d", "10", text_to_type + " "], capture_output=True, text=True, check=False)
                    return res.returncode == 0
                success = await loop.run_in_executor(None, _type_into_window)
                return self._json_response({"success": success, "typed": text_to_type})
            except Exception as e:
                return self._json_response({"error": str(e)}, status=500)

        # 2g. API: GET /api/action/read_active_text (Fetch highlighted text from active open app)
        if path == "/api/action/read_active_text" and method == "GET":
            loop = asyncio.get_running_loop()
            def _get_active_text():
                # 1. Primary selection (highlighted text with cursor/mouse in any app)
                try:
                    res = subprocess.run(["wl-paste", "--primary", "-t", "text/plain"], capture_output=True, text=True, check=False)
                    txt = res.stdout.strip()
                    if txt and txt != "Nothing is copied":
                        return {"text": txt, "source": "primary_selection"}
                except Exception:
                    pass
                # 2. Regular clipboard
                try:
                    res = subprocess.run(["wl-paste", "-t", "text/plain"], capture_output=True, text=True, check=False)
                    txt = res.stdout.strip()
                    if txt and txt != "Nothing is copied":
                        return {"text": txt, "source": "clipboard"}
                except Exception:
                    pass
                return {"text": "", "error": "No text highlighted in active window"}
            result = await loop.run_in_executor(None, _get_active_text)
            return self._json_response(result)

        # 2h. API: POST /api/action/copy_text (Copies text directly to Wayland system clipboard)
        if path == "/api/action/copy_text" and method == "POST":
            try:
                payload = json.loads(body.decode("utf-8")) if body else {}
                text_to_copy = payload.get("text", "")
                if text_to_copy:
                    loop = asyncio.get_running_loop()
                    await loop.run_in_executor(None, lambda: subprocess.run(["wl-copy", text_to_copy], check=False))
                return self._json_response({"status": "ok", "copied": True})
            except Exception as e:
                return self._json_response({"error": str(e)}, status=500)

        # 2i. API: POST /api/overlay/workspace_mode (Toggle "Only S" special Caelestia workspace)
        if path == "/api/overlay/workspace_mode" and method in ("POST", "GET"):
            if method == "POST":
                try:
                    payload = json.loads(body.decode("utf-8")) if body else {}
                    only_s = bool(payload.get("only_s", False))
                    self._only_s_mode = only_s
                    if only_s:
                        lua_cmd = """
local wins = hl.get_windows()
for _, win in ipairs(wins) do
    if win.class == 'astra-overlay' then
        if win.pinned then
            hl.dispatch(hl.dsp.window.pin({ window = win }))
        end
        hl.dispatch(hl.dsp.window.move({ workspace = 'special:special', window = win }))
        break
    end
end
"""
                    else:
                        lua_cmd = """
local wins = hl.get_windows()
local active_ws = hl.get_active_workspace()
local target_ws = (active_ws and active_ws.id) and tostring(active_ws.id) or '1'
for _, win in ipairs(wins) do
    if win.class == 'astra-overlay' then
        hl.dispatch(hl.dsp.window.move({ workspace = target_ws, window = win }))
        if not win.pinned then
            hl.dispatch(hl.dsp.window.pin({ window = win }))
        end
        break
    end
end
"""
                    loop = asyncio.get_running_loop()
                    await loop.run_in_executor(None, lambda: subprocess.Popen(["hyprctl", "repl", lua_cmd], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
                    return self._json_response({"status": "ok", "only_s": only_s})
                except Exception as e:
                    return self._json_response({"error": str(e)}, status=500)
            else:
                return self._json_response({"status": "ok", "only_s": getattr(self, "_only_s_mode", False)})

        # 3. API: POST /api/confirm (Level 2 Security Action Confirmation)
        if path == "/api/confirm" and method == "POST":
            try:
                payload = json.loads(body.decode("utf-8"))
                req_id = payload.get("request_id")
                approved = bool(payload.get("approved", False))
                success = self.engine.resolve_confirmation(req_id, approved)
                return self._json_response({"success": success, "request_id": req_id, "approved": approved})
            except Exception as e:
                return self._json_response({"error": str(e)}, status=400)

        # 4. API: GET /api/llm/status
        if path == "/api/llm/status" and method == "GET":
            online = await self.llm_client.is_available_async()
            model_ready = self.llm_client.is_model_ready()
            models = await self.llm_client.list_models_async() if online else []
            return self._json_response({
                "online": online,
                "model_ready": model_ready,
                "provider": self.llm_client.provider,
                "is_cloud": self.llm_client.is_cloud,
                "has_api_key": bool(self.llm_client.api_key),
                "configured_model": self.llm_client.default_model,
                "base_url": self.llm_client.base_url,
                "installed_models": models
            })

        # 4b. API: POST /api/settings/api_key
        if path == "/api/settings/api_key" and method == "POST":
            try:
                payload = json.loads(body.decode("utf-8")) if body else {}
                key = payload.get("api_key", "").strip()
                prov = payload.get("provider")
                mod = payload.get("model")
                new_cfg = save_api_key(key, prov, mod)
                self.llm_client.reload_config()
                return self._json_response({
                    "status": "saved",
                    "provider": new_cfg.api_provider,
                    "model": new_cfg.api_model,
                    "has_api_key": bool(new_cfg.api_key)
                })
            except Exception as e:
                return self._json_response({"error": str(e)}, status=400)

        # 5. API: POST /api/llm/pull
        if path == "/api/llm/pull" and method == "POST":
            try:
                payload = json.loads(body.decode("utf-8"))
                model_name = payload.get("model", get_config().ollama_model)

                # Start pull in background executor
                loop = asyncio.get_running_loop()

                def _progress(chunk: Dict[str, Any]) -> None:
                    self.event_bus.publish_threadsafe(
                        EventType.SYSTEM_STATUS,
                        {"subsystem": "llm_pull", "model": model_name, "chunk": chunk}
                    )

                loop.run_in_executor(None, self.llm_client.pull_model, model_name, _progress)
                return self._json_response({"status": "pulling", "model": model_name})
            except Exception as e:
                return self._json_response({"error": str(e)}, status=400)

        # 6. API: /api/memory (GET, POST, DELETE)
        if path.startswith("/api/memory"):
            if method == "GET":
                params = urllib.parse.parse_qs(query)
                cat = params.get("category", [None])[0]
                memories = self.engine.memory_manager.list_memories(category=cat, limit=50)
                items = [
                    {
                        "item_id": m.item_id,
                        "category": m.category,
                        "key": m.key,
                        "content": m.content,
                        "timestamp": m.timestamp.isoformat()
                    }
                    for m in memories
                ]
                return self._json_response({"memories": items})

            elif method == "POST":
                try:
                    payload = json.loads(body.decode("utf-8")) if body else {}
                    cat = payload.get("category", "long_term")
                    k = payload.get("key", f"note_{int(datetime.now(timezone.utc).timestamp())}")
                    c = payload.get("content", "")
                    if not c:
                        return self._json_response({"error": "Empty content"}, status=400)
                    item = self.engine.memory_manager.save_memory(category=cat, key=k, content=c)
                    return self._json_response({"status": "saved", "item_id": item.item_id, "category": cat, "key": k})
                except Exception as e:
                    return self._json_response({"error": str(e)}, status=400)

            elif method == "DELETE":
                try:
                    params = urllib.parse.parse_qs(query)
                    item_id = params.get("id", [None])[0]
                    if item_id:
                        deleted = self.engine.memory_manager.delete_memory(item_id)
                        return self._json_response({"status": "deleted" if deleted else "not_found", "item_id": item_id})
                    else:
                        self.engine.memory_manager.clear_all_memories()
                        return self._json_response({"status": "cleared_all"})
                except Exception as e:
                    return self._json_response({"error": str(e)}, status=400)

        # 7. API: GET /api/tts?text=... (MP3 audio stream for Web UI)
        if path == "/api/tts" and method in ("GET", "HEAD"):
            params = urllib.parse.parse_qs(query)
            text = params.get("text", [""])[0]
            if not text:
                return self._json_response({"error": "Empty text"}, status=400)

            audio_data = await self.tts_engine.synthesize(text)
            if not audio_data:
                return self._json_response({"error": "TTS synthesis failed"}, status=500)

            header = (
                f"HTTP/1.1 200 OK\r\n"
                f"Content-Type: audio/mpeg\r\n"
                f"Content-Length: {len(audio_data)}\r\n"
                f"Cache-Control: public, max-age=86400\r\n"
                f"Access-Control-Allow-Origin: *\r\n\r\n"
            )
            if method == "HEAD":
                return header.encode("utf-8")
            return header.encode("utf-8") + audio_data

        # 8. API: POST /api/tts/system_play (Play directly on Linux desktop audio)
        if path == "/api/tts/system_play" and method == "POST":
            try:
                payload = json.loads(body.decode("utf-8")) if body else {}
                text = payload.get("text", "")
                if text:
                    cleaned = clean_text_for_speech(text)
                    if len(cleaned) > 400:
                        cleaned = cleaned[:400].rsplit(".", 1)[0] + "."
                    cache_file = self.tts_engine._get_cache_path(cleaned)
                    if not cache_file.exists():
                        await self.tts_engine.synthesize(cleaned)
                    if cache_file.exists():
                        self.tts_engine.play_system_audio(cache_file)
                        return self._json_response({"status": "playing", "device": "desktop_speakers"})
                return self._json_response({"status": "ignored", "reason": "empty text"})
            except Exception as e:
                return self._json_response({"error": str(e)}, status=500)

        # 9. Static Frontend File Serving
        return self._serve_static_file(path)

    async def _handle_ptt_audio(self) -> None:
        """Transcribes recorded audio from Push-to-Talk and executes according to active mode."""
        await asyncio.sleep(0.05)
        mic_file = Path("/tmp/astra_mic.wav")
        if not mic_file.exists():
            return
        try:
            with open(mic_file, "rb") as f:
                audio_bytes = f.read()
        except Exception:
            return

        if len(audio_bytes) < 3200:
            await self.event_bus.publish(Event(event_type=EventType.VOICE_STATE, data={"action": "idle", "message": "Ready"}))
            return

        loop = asyncio.get_running_loop()
        try:
            transcript = await loop.run_in_executor(
                None, lambda: self.voice_perception.process_audio(audio_bytes).strip()
            )
        except Exception as e:
            logger.warning(f"Push-to-Talk transcription: {e}")
            transcript = ""

        if not transcript:
            await self.event_bus.publish(Event(event_type=EventType.VOICE_STATE, data={"action": "no_speech", "message": "No speech detected"}))
            return

        logger.info(f"Push-to-Talk transcript: '{transcript}' [mode={self._current_mode}]")
        await self.event_bus.publish(Event(event_type=EventType.VOICE_STATE, data={"action": "transcript", "transcript": transcript, "mode": self._current_mode}))

        # Route by active mode
        if self._current_mode == "dictate":
            # Option 2: Dictate into active open window
            astra_bin = Path(__file__).resolve().parent.parent.parent.parent / "bin" / "wtype"
            wtype_bin = str(astra_bin) if astra_bin.exists() else "wtype"
            await loop.run_in_executor(None, lambda: subprocess.run([wtype_bin, "-d", "10", transcript + " "], check=False))
            await self.event_bus.publish(Event(event_type=EventType.VOICE_STATE, data={"action": "dictated", "typed": transcript}))

        elif self._current_mode == "read":
            # Option 3: Read active app text aloud
            try:
                res = subprocess.run(["wl-paste", "--primary", "-t", "text/plain"], capture_output=True, text=True, check=False)
                txt = res.stdout.strip()
                if not txt or txt == "Nothing is copied":
                    res = subprocess.run(["wl-paste", "-t", "text/plain"], capture_output=True, text=True, check=False)
                    txt = res.stdout.strip()
                if txt and txt != "Nothing is copied":
                    dur = await self.tts_engine.speak_system_async(txt)
                    await self.event_bus.publish(Event(event_type=EventType.VOICE_STATE, data={"action": "reply", "prompt": "Selected Text", "response": txt, "duration": dur}))
            except Exception as e:
                logger.error(f"Read aloud error: {e}")

        else:
            # Option 1: Command Mode (Questions, Spotify, Linux commands)
            res = await self.engine.execute_request_async(transcript)
            reply_text = res.get("ai_response", "Done.")
            dur = await self.tts_engine.speak_system_async(reply_text)
            await self.event_bus.publish(Event(event_type=EventType.VOICE_STATE, data={"action": "reply", "prompt": transcript, "response": reply_text, "duration": dur}))

    def _serve_static_file(self, path: str) -> bytes:
        """Safely serves static frontend files from static_dir."""
        rel_path = path.lstrip("/") or "index.html"
        if rel_path in ("companion", "overlay"):
            rel_path = "companion.html"

        safe_path = (self.static_dir / rel_path).resolve()

        # Prevent directory traversal
        try:
            safe_path.relative_to(self.static_dir.resolve())
        except ValueError:
            return b"HTTP/1.1 403 Forbidden\r\n\r\n403 Forbidden"

        if not safe_path.exists() or safe_path.is_dir():
            # Try index.html for SPA routes
            safe_path = self.static_dir / "index.html"
            if not safe_path.exists():
                return b"HTTP/1.1 404 Not Found\r\n\r\n404 Not Found"

        mime_type, _ = mimetypes.guess_type(str(safe_path))
        mime_type = mime_type or "application/octet-stream"

        try:
            with open(safe_path, "rb") as f:
                content = f.read()

            header = (
                f"HTTP/1.1 200 OK\r\n"
                f"Content-Type: {mime_type}\r\n"
                f"Content-Length: {len(content)}\r\n"
                f"Cache-Control: no-cache, no-store, must-revalidate\r\n"
                f"Pragma: no-cache\r\n"
                f"Expires: 0\r\n"
                f"Access-Control-Allow-Origin: *\r\n\r\n"
            )
            return header.encode("utf-8") + content
        except Exception as e:
            return f"HTTP/1.1 500 Internal Error\r\n\r\n{e}".encode("utf-8")

    def _json_response(self, data: Any, status: int = 200) -> bytes:
        content = json.dumps(data, indent=2).encode("utf-8")
        status_text = "OK" if status == 200 else ("Not Found" if status == 404 else "Error")
        header = (
            f"HTTP/1.1 {status} {status_text}\r\n"
            f"Content-Type: application/json\r\n"
            f"Content-Length: {len(content)}\r\n"
            f"Access-Control-Allow-Origin: *\r\n"
            f"Access-Control-Allow-Headers: Content-Type\r\n\r\n"
        )
        return header.encode("utf-8") + content


async def run_server(host: Optional[str] = None, port: Optional[int] = None) -> None:
    """Entrypoint to launch the server and keep running."""
    server = AsyncGUIServer(host=host, port=port)
    await server.start()
    try:
        while True:
            await asyncio.sleep(3600)
    except (asyncio.CancelledError, KeyboardInterrupt):
        await server.stop()
