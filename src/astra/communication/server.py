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
from typing import Any, Dict, Optional
import urllib.parse

from astra import __version__
from astra.brain.llm import get_llm_client
from astra.communication.event_bus import AsyncEventBus, EventType, get_event_bus
from astra.config.config import get_config, save_api_key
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
        self.tts_engine = TTSEngine()

        if static_dir:
            self.static_dir = static_dir
        else:
            self.static_dir = Path(__file__).parent / "static"

        self.server: Optional[asyncio.Server] = None
        self._is_running = False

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
                "llm_model": config.ollama_model,
                "capabilities": caps,
                "status": "operational"
            }
            return self._json_response(data)

        # 2. API: POST /api/run
        if path == "/api/run" and method == "POST":
            try:
                payload = json.loads(body.decode("utf-8"))
                query = payload.get("query") or payload.get("text", "")
                if not query:
                    return self._json_response({"error": "Empty query"}, status=400)

                # Fire task asynchronously in background or await
                # For responsiveness we run it and return the plan/result
                result = await self.engine.execute_request_async(query)
                return self._json_response(result)
            except Exception as e:
                logger.error(f"Error processing /api/run: {e}")
                return self._json_response({"error": str(e)}, status=500)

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

    def _serve_static_file(self, path: str) -> bytes:
        """Safely serves static frontend files from static_dir."""
        rel_path = path.lstrip("/") or "index.html"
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
