"""
FastAPI Application Factory and Server Lifecycle for Astra 2.0.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import json
import logging
import os
from pathlib import Path
import shutil
import subprocess
from typing import AsyncGenerator, Optional

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse

from astra.actuators.registry import ActuatorRegistry
from astra.api.routes.chat import router as chat_router
from astra.api.routes.events import router as events_router
from astra.api.routes.screen import router as screen_router
from astra.api.routes.security import router as security_router
from astra.api.routes.system import router as system_router
from astra.api.routes.voice import router as voice_router
from astra.brain.providers.factory import get_llm_provider
from astra.brain.providers.ollama_provider import OllamaProvider
from astra.brain.reasoning import ReasoningEngine
from astra.config.settings import AstraSettings, get_settings
from astra.core.lifecycle import DaemonLifecycleManager
from astra.events.events import BaseEvent, WindowChanged
from astra.perception.hyprland import HyprlandListener
from astra.perception.privacy import PrivacyGuard
from astra.perception.screen import ScreenCaptureEngine
from astra.security.audit import AuditLogger
from astra.security.emergency_stop import EmergencyStopManager
from astra.security.gateway import SecurityGateway
from astra.services.nixi_service import NixiService
from astra.services.briefing import DailyBriefingService
from astra.integrations.manager import IntegrationManager
from astra.integrations.phone.service import PhoneIntegrationService
from astra.integrations.calendar.service import GoogleCalendarService
from astra.integrations.gmail.service import GoogleGmailService
from astra.voice.pipeline import SentenceTTSStreamer, VoicePipeline


logger = logging.getLogger("astra.api.app")

_PROJECT_ROOT = Path(__file__).resolve().parents[3]


def _astra_overlay_running() -> bool:
    """Returns True if the Astra floating notch window is present in Hyprland."""
    try:
        res = subprocess.run(
            ["hyprctl", "clients", "-j"],
            capture_output=True,
            text=True,
            check=False,
            timeout=3,
        )
        if res.returncode != 0:
            return False
        for client in json.loads(res.stdout or "[]"):
            if client.get("class") == "astra-overlay":
                return True
    except Exception as e:
        logger.debug("Overlay status check failed: %s", e)
    return False


def _stop_astra_overlay() -> None:
    """Terminates the floating companion process."""
    if shutil.which("pkill"):
        subprocess.run(["pkill", "-f", "astra.cli float"], check=False)
        subprocess.run(["pkill", "-f", "astra.cli companion"], check=False)


def _start_astra_overlay() -> None:
    """Launches the floating companion detached from the daemon."""
    python_bin = _PROJECT_ROOT / ".venv" / "bin" / "python"
    if not python_bin.exists():
        python_bin = Path(shutil.which("python3") or "python3")
    env = {**os.environ, "PYTHONPATH": str(_PROJECT_ROOT / "src")}
    try:
        subprocess.Popen(
            ["setsid", str(python_bin), "-m", "astra.cli", "float", "--silent"],
            cwd=str(_PROJECT_ROOT),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except Exception as e:
        logger.warning("Could not start Astra overlay: %s", e)


def create_app(
    lifecycle: Optional[DaemonLifecycleManager] = None,
    settings: Optional[AstraSettings] = None,
) -> FastAPI:
    """
    Constructs and configures the Astra 2.0 FastAPI application.

    :param lifecycle: Optional DaemonLifecycleManager instance. If provided,
                      lifespan events will manage its startup and shutdown.
    :param settings: Application configuration settings.
    """
    app_settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
        # Startup
        if lifecycle and not lifecycle.is_running:
            await lifecycle.startup()
            if lifecycle.memory_service and hasattr(app.state, "reasoning_engine") and app.state.reasoning_engine:
                app.state.reasoning_engine.memory = lifecycle.memory_service
                if lifecycle.memory_service.session_factory:
                    app.state.reasoning_engine.audit = AuditLogger(
                        session_factory=lifecycle.memory_service.session_factory
                    )

        # Start Hyprland listener
        listener = getattr(app.state, "hyprland_listener", None)
        if listener:
            try:
                await listener.start()
            except Exception as e:
                logger.warning("Could not start Hyprland listener: %s", e)

        # Initialize Real-World Integrations (Phone / KDE Connect)
        integration_manager = getattr(app.state, "integration_manager", None)
        if integration_manager:
            try:
                await integration_manager.initialize_all()
            except Exception as e:
                logger.warning("Could not initialize integrations: %s", e)

        # Full Astra Mode: always-on listening gated by the spoken wake word.
        startup_pipeline = getattr(app.state, "voice_pipeline", None)
        if startup_pipeline and app_settings.voice.full_astra_mode:
            try:
                await startup_pipeline.start_full_astra()
                logger.info(
                    "Full Astra Mode auto-started (wake word '%s').", startup_pipeline.wake_word
                )
            except Exception as e:
                logger.warning("Could not auto-start Full Astra Mode: %s", e)

        yield

        # Disengage Full Astra Mode and release the microphone before teardown
        shutdown_pipeline = getattr(app.state, "voice_pipeline", None)
        if shutdown_pipeline:
            try:
                await shutdown_pipeline.set_full_astra(False)
            except Exception:
                pass
            try:
                await shutdown_pipeline.stop_capture()
            except Exception:
                pass

        # Teardown Integrations
        if integration_manager:
            try:
                await integration_manager.shutdown_all()
            except Exception:
                pass

        # Teardown Hyprland listener
            try:
                await listener.stop()
            except Exception:
                pass

        if lifecycle and lifecycle.is_running:
            await lifecycle.shutdown()

    app = FastAPI(
        title="Astra 2.0 Daemon API",
        description="External Service Boundary for Astra Linux AI Operating Assistant",
        version="2.0.0",
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
        lifespan=lifespan,
    )

    # Enable CORS for local Wayland UI companions and local development
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Attach settings and services directly to state
    app.state.settings = app_settings
    app.state.nixi_service = NixiService()
    if lifecycle:
        app.state.lifecycle = lifecycle
        app.state.event_bus = lifecycle.event_bus

        gateway = SecurityGateway(event_bus=lifecycle.event_bus, settings=app_settings)
        emergency = EmergencyStopManager(event_bus=lifecycle.event_bus, gateway=gateway)

        audit = None
        if lifecycle.memory_service and lifecycle.memory_service.session_factory:
            audit = AuditLogger(session_factory=lifecycle.memory_service.session_factory)

        provider = get_llm_provider(settings=app_settings)
        ollama_fallback = OllamaProvider(
            base_url="http://localhost:11434",
            primary_model=app_settings.ai.fallback_model or "qwen2.5:3b",
        )

        # Desktop perception & screen awareness
        privacy = PrivacyGuard()
        screen_engine = ScreenCaptureEngine(event_bus=lifecycle.event_bus, privacy_guard=privacy)
        hyprland_listener = HyprlandListener(event_bus=lifecycle.event_bus, privacy_guard=privacy)
        lifecycle.event_bus.subscribe(WindowChanged, screen_engine.on_window_changed)

        engine = ReasoningEngine(
            llm_provider=provider,
            security_gateway=gateway,
            memory_service=lifecycle.memory_service,
            audit_logger=audit,
            fallback_provider=ollama_fallback,
            screen_engine=screen_engine,
        )

        app.state.security_gateway = gateway
        app.state.emergency_stop = emergency
        app.state.reasoning_engine = engine

        # Real-World Integrations Manager & Phone Integration (KDE Connect)
        phone_service = PhoneIntegrationService(event_bus=lifecycle.event_bus, settings=app_settings)
        integration_manager = IntegrationManager(event_bus=lifecycle.event_bus, settings=app_settings)
        integration_manager.register(phone_service)
        app.state.integration_manager = integration_manager
        app.state.phone_service = phone_service

        # Google Calendar Integration
        calendar_service = GoogleCalendarService()
        app.state.calendar_service = calendar_service

        # Google Gmail Integration
        gmail_service = GoogleGmailService()
        app.state.gmail_service = gmail_service

        # Daily Briefing Service wired to real integrations
        briefing_service = DailyBriefingService(
            calendar_service=calendar_service,
            gmail_service=gmail_service,
            nixi_service=app.state.nixi_service,
            memory_service=lifecycle.memory_service,
        )

        # Actuator registry initialization & tool binding
        actuators = ActuatorRegistry(
            emergency_stop=emergency,
            nixi_service=app.state.nixi_service,
            phone_service=phone_service,
            calendar_service=calendar_service,
            gmail_service=gmail_service,
            briefing_service=briefing_service,
        )
        actuators.register_all_with_engine(engine)
        app.state.actuators = actuators
        app.state.notification_manager = actuators.notification.manager
        app.state.briefing_service = actuators.briefing.service
        app.state.research_service = actuators.research.service

        # Voice pipeline & instant barge-in
        voice_pipeline = VoicePipeline(event_bus=lifecycle.event_bus, reasoning_engine=engine)
        app.state.voice_pipeline = voice_pipeline

        # Allow timers/reminders to speak and publish events through the daemon.
        app.state.nixi_service.bind(event_bus=lifecycle.event_bus, voice_pipeline=voice_pipeline)

        app.state.privacy_guard = privacy
        app.state.screen_engine = screen_engine
        app.state.hyprland_listener = hyprland_listener
        app.state.companion_history = []
    else:
        app.state.lifecycle = None
        app.state.event_bus = None
        app.state.security_gateway = None
        app.state.emergency_stop = None
        app.state.reasoning_engine = None
        app.state.actuators = None
        app.state.privacy_guard = None
        app.state.screen_engine = None
        app.state.hyprland_listener = None
        app.state.voice_pipeline = None
        app.state.companion_history = []

    # Register routers
    app.include_router(system_router)
    app.include_router(events_router)
    app.include_router(chat_router)
    app.include_router(security_router)
    app.include_router(screen_router)
    app.include_router(voice_router)

    @app.get("/", tags=["root"])
    async def root():
        return {
            "app": "Astra",
            "version": "2.0.0",
            "status": "online",
            "docs": "/docs",
        }

    @app.get("/api/status", include_in_schema=False)
    @app.get("/status", include_in_schema=False)
    async def legacy_status(request: Request):
        engine = getattr(request.app.state, "reasoning_engine", None)
        llm = getattr(engine, "llm", None) if engine else None
        model_name = getattr(llm, "primary_model", None) or getattr(llm, "model_name", None)
        settings = getattr(request.app.state, "settings", None)
        if not model_name:
            if settings and settings.ai.api_key:
                model_name = settings.ai.primary_model
            else:
                model_name = (settings.ai.fallback_model if settings else None) or "qwen2.5:3b"
        provider_type = "ollama" if (not settings or not settings.ai.api_key) else settings.ai.provider
        return {
            "status": "online",
            "version": "2.0.0",
            "llm_online": True,
            "stt_online": True,
            "llm_model": model_name,
            "default_model": model_name,
            "provider": provider_type,
        }

    @app.get("/api/v2/phone/status", tags=["phone"])
    async def get_phone_status(request: Request):
        service = getattr(request.app.state, "phone_service", None)
        if not service:
            return {"status": "offline", "connected": False, "message": "Phone integration not initialized."}
        return await service.get_status()

    @app.get("/api/v2/phone/health", tags=["phone"])
    async def get_phone_health(request: Request):
        service = getattr(request.app.state, "phone_service", None)
        if not service:
            return {"status": "offline", "connected": False, "message": "Phone integration not initialized."}
        return await service.health_check()

    @app.post("/api/v2/phone/ring", tags=["phone"])
    async def ring_phone_endpoint(request: Request):
        service = getattr(request.app.state, "phone_service", None)
        if not service:
            return {"status": "error", "message": "Phone integration not initialized."}
        return await service.ring_phone()

    @app.get("/api/v2/phone/sms", tags=["phone"])
    async def get_phone_sms(request: Request, limit: int = 10):
        service = getattr(request.app.state, "phone_service", None)
        if not service:
            return {"status": "error", "messages": [], "message": "Phone integration not initialized."}
        return await service.list_messages(limit=limit)

    @app.get("/api/v2/phone/contacts", tags=["phone"])
    async def get_phone_contacts(request: Request, limit: int = 30):
        service = getattr(request.app.state, "phone_service", None)
        if not service:
            return {"status": "error", "contacts": [], "message": "Phone integration not initialized."}
        contacts = service.contacts.list_all(limit=limit)
        return {"status": "success", "contacts": contacts}

    @app.post("/api/v2/phone/call", tags=["phone"])
    async def trigger_phone_call(request: Request):
        service = getattr(request.app.state, "phone_service", None)
        if not service:
            return {"status": "error", "message": "Phone integration not initialized."}
        try:
            body = await request.json()
        except Exception:
            body = {}
        recipient = (body.get("recipient") or body.get("phone") or body.get("number") or "").strip()
        if not recipient:
            return {"status": "error", "message": "Recipient is required to place a call."}
        return await service.initiate_call(recipient)

    # Bridge endpoints for native GTK3/WebKit2 companion overlay
    @app.post("/api/run", include_in_schema=False)
    async def companion_run(request: Request):
        try:
            payload = await request.json()
        except Exception:
            payload = {}
        query = (payload.get("query") or payload.get("text") or payload.get("input") or payload.get("prompt") or "").strip()
        logger.info("Companion /api/run called with query='%s'", query)
        reasoning_engine = getattr(request.app.state, "reasoning_engine", None)
        if not query:
            # An empty query with reset_history is the companion's "new conversation"
            # signal: clear the shared server-side history instead of answering.
            if payload.get("reset_history") or payload.get("clear"):
                if not hasattr(request.app.state, "companion_history"):
                    request.app.state.companion_history = []
                request.app.state.companion_history.clear()
                if reasoning_engine and hasattr(reasoning_engine, "clear_history"):
                    reasoning_engine.clear_history()
                return {
                    "status": "success",
                    "reset": True,
                    "ai_response": "",
                    "response": "",
                }
            return {
                "ai_response": "Hey Kartik! What's on your mind?",
                "response": "Hey Kartik! What's on your mind?",
                "result": "Hey Kartik! What's on your mind?",
                "message": "Hey Kartik! What's on your mind?",
                "status": "success",
            }

        if reasoning_engine:
            try:
                if not hasattr(request.app.state, "companion_history"):
                    request.app.state.companion_history = []
                history = request.app.state.companion_history

                if payload.get("reset_history") or payload.get("clear"):
                    history.clear()
                    if hasattr(reasoning_engine, "clear_history"):
                        reasoning_engine.clear_history()

                try:
                    res = await asyncio.wait_for(
                        reasoning_engine.execute_turn(user_input=query),
                        timeout=35.0,
                    )
                except asyncio.TimeoutError:
                    logger.error("Companion /api/run timed out after 35s for query: %s", query)
                    return {
                        "ai_response": "Request timed out waiting for the AI response. Please try again.",
                        "response": "Request timed out waiting for the AI response. Please try again.",
                        "status": "error",
                    }
                content = res.get("content") or "Completed."

                history.append({"role": "user", "content": query})
                history.append({"role": "assistant", "content": content})
                if len(history) > 50:
                    del history[:-50]

                import time
                from astra.voice.text_cleaner import extract_crux
                crux = extract_crux(content)
                dur = max(1.5, len(crux.split()) * 0.35)
                turn_id = time.time()

                voice_pipeline = getattr(request.app.state, "voice_pipeline", None)
                if voice_pipeline:
                    voice_pipeline._latest_query = query
                    voice_pipeline._latest_response = crux
                    voice_pipeline._latest_crux = crux
                    voice_pipeline._latest_full_response = content
                    voice_pipeline._latest_turn_id = turn_id

                return {
                    "ai_response": crux,
                    "response": crux,
                    "crux": crux,
                    "full_response": content,
                    "result": content,
                    "message": crux,
                    "duration": dur,
                    "turn_id": turn_id,
                    "tool_calls_executed": res.get("tool_calls_executed", []),
                    "status": "success",
                }
            except Exception as e:
                logger.error("Error executing companion command: %s", e)
                return {
                    "ai_response": f"Encountered an error: {e}",
                    "response": f"Encountered an error: {e}",
                    "status": "error",
                }

        return {
            "ai_response": f"Echo: {query}",
            "response": f"Echo: {query}",
            "status": "success",
        }

    @app.get("/api/chat/history", include_in_schema=False)
    @app.get("/api/run/history", include_in_schema=False)
    async def get_chat_history(request: Request):
        reasoning_engine = getattr(request.app.state, "reasoning_engine", None)
        if reasoning_engine and hasattr(reasoning_engine, "get_recent_history"):
            return {"status": "ok", "history": reasoning_engine.get_recent_history(limit=50)}
        return {"status": "ok", "history": []}

    @app.post("/api/chat/clear", include_in_schema=False)
    @app.post("/api/run/clear", include_in_schema=False)
    async def clear_chat_history(request: Request):
        reasoning_engine = getattr(request.app.state, "reasoning_engine", None)
        if reasoning_engine and hasattr(reasoning_engine, "clear_history"):
            reasoning_engine.clear_history()
        return {"status": "ok", "message": "Chat history cleared."}

    # Real-time Simultaneous Token + Piper Neural Speech Streaming Endpoint
    @app.post("/api/run/stream", include_in_schema=False)
    @app.get("/api/run/stream", include_in_schema=False)
    async def companion_run_stream(request: Request):
        if request.method == "POST":
            try:
                payload = await request.json()
            except Exception:
                payload = {}
            query = (payload.get("query") or payload.get("text") or payload.get("input") or payload.get("prompt") or "").strip()
            speak = payload.get("speak", True)
        else:
            query = request.query_params.get("query", "").strip()
            speak = request.query_params.get("speak", "true").lower() == "true"

        if not query:
            async def _empty_stream():
                yield "event: token\ndata: {\"delta\": \"Hey Kartik! What's on your mind?\"}\n\n"
                yield "event: done\ndata: {\"content\": \"Hey Kartik! What's on your mind?\"}\n\n"
            return StreamingResponse(_empty_stream(), media_type="text/event-stream")

        reasoning_engine = getattr(request.app.state, "reasoning_engine", None)
        voice_pipeline = getattr(request.app.state, "voice_pipeline", None)

        if not reasoning_engine:
            async def _no_engine_stream():
                yield f"event: token\ndata: {json.dumps({'delta': 'Astra reasoning engine offline.'})}\n\n"
                yield f"event: done\ndata: {json.dumps({'content': 'Astra reasoning engine offline.'})}\n\n"
            return StreamingResponse(_no_engine_stream(), media_type="text/event-stream")

        if not hasattr(request.app.state, "companion_history"):
            request.app.state.companion_history = []
        history = request.app.state.companion_history

        async def stream_generator() -> AsyncGenerator[str, None]:
            cancelled = False
            audio_streamer: Optional[SentenceTTSStreamer] = None
            streaming_reply = bool(speak and voice_pipeline and hasattr(voice_pipeline, "tts"))
            if streaming_reply:
                audio_streamer = SentenceTTSStreamer(tts=voice_pipeline.tts)
                await audio_streamer.start()
                # Let barge-in stop chat speech too: the voice pipeline owns the
                # interrupt path, so the streamer must be registered with it.
                if hasattr(voice_pipeline, "attach_streamer"):
                    voice_pipeline.attach_streamer(audio_streamer)

            full_reply = []
            try:
                async for chunk in reasoning_engine.stream_turn(
                    user_input=query,
                    conversation_history=history[-10:],
                ):
                    chunk_type = chunk.get("type")
                    if chunk_type == "token":
                        delta = chunk.get("delta", "")
                        full_reply.append(delta)
                        if audio_streamer:
                            await audio_streamer.push_chunk(delta)
                        yield f"event: token\ndata: {json.dumps({'delta': delta})}\n\n"
                    elif chunk_type == "done":
                        content = chunk.get("content", "".join(full_reply))
                        history.append({"role": "user", "content": query})
                        history.append({"role": "assistant", "content": content})
                        if len(history) > 20:
                            del history[:-20]
                        yield f"event: done\ndata: {json.dumps({'content': content})}\n\n"
            except (asyncio.CancelledError, GeneratorExit):
                cancelled = True
                raise
            except Exception as e:
                logger.error("Error in companion_run_stream: %s", e)
                yield f"event: error\ndata: {json.dumps({'error': str(e)})}\n\n"
            finally:
                if audio_streamer:
                    if cancelled:
                        # Client went away: discard queued speech instead of
                        # playing the rest of a reply nobody is waiting for.
                        audio_streamer.stop()
                        if voice_pipeline and hasattr(voice_pipeline, "detach_streamer"):
                            voice_pipeline.detach_streamer(audio_streamer)
                    else:
                        if voice_pipeline and hasattr(voice_pipeline, "detach_streamer"):
                            voice_pipeline.detach_streamer(audio_streamer)
                        asyncio.create_task(audio_streamer.finish())

        return StreamingResponse(
            stream_generator(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    # Server-Sent Events (SSE) stream for companion overlay (PTT, eye animations, teleprompter)
    @app.get("/api/events", include_in_schema=False)
    async def companion_events_stream(request: Request):
        event_bus = getattr(request.app.state, "event_bus", None)
        if not event_bus:
            async def _empty():
                yield "event: error\ndata: {\"error\": \"No event bus\"}\n\n"
            return StreamingResponse(_empty(), media_type="text/event-stream")

        client_queue: asyncio.Queue[BaseEvent] = asyncio.Queue(maxsize=100)

        def _on_event(event: BaseEvent) -> None:
            try:
                client_queue.put_nowait(event)
            except asyncio.QueueFull:
                pass

        unsub = event_bus.subscribe(BaseEvent, _on_event)

        max_events_raw = request.query_params.get("max_events")
        max_events = int(max_events_raw) if max_events_raw and max_events_raw.isdigit() else None

        async def _stream() -> AsyncGenerator[str, None]:
            yield ": connected\n\n"
            events_yielded = 0
            poll_timeout = 0.5 if max_events is not None else 15.0
            try:
                while True:
                    if max_events is not None and events_yielded >= max_events:
                        break
                    try:
                        ev = await asyncio.wait_for(client_queue.get(), timeout=poll_timeout)
                        payload = json.dumps(ev.to_dict())
                        yield f"event: message\ndata: {payload}\n\n"
                        events_yielded += 1
                    except asyncio.TimeoutError:
                        if max_events is not None:
                            break
                        yield ": ping\n\n"
            except (asyncio.CancelledError, GeneratorExit):
                pass
            finally:
                unsub()

        return StreamingResponse(
            _stream(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    # Companion active mode selector (command, dictate, read)
    @app.post("/api/mode", include_in_schema=False)
    @app.get("/api/mode", include_in_schema=False)
    async def companion_mode(request: Request):
        voice_pipeline = getattr(request.app.state, "voice_pipeline", None)
        if request.method == "POST":
            try:
                payload = await request.json()
            except Exception:
                payload = {}
            mode = payload.get("mode", "command")
            request.app.state.companion_mode = mode
            if voice_pipeline:
                voice_pipeline.current_mode = mode
            return {"status": "ok", "mode": mode}
        cur_mode = getattr(voice_pipeline, "current_mode", "command") if voice_pipeline else "command"
        return {"mode": cur_mode}

    @app.api_route("/api/voice/full_astra_local", methods=["GET", "POST"], include_in_schema=False)
    async def companion_full_astra_toggle(request: Request):
        """Local panel toggle for Full Astra Mode (always-on wake-word listening)."""
        voice_pipeline = getattr(request.app.state, "voice_pipeline", None)
        if not voice_pipeline:
            return {"status": "unavailable", "enabled": False, "state": "IDLE"}

        payload = {}
        if request.method == "POST":
            try:
                payload = await request.json()
            except Exception:
                payload = {}

        requested = payload.get("enabled")
        if requested is None:
            requested = not voice_pipeline.is_full_astra_active

        await voice_pipeline.set_full_astra(bool(requested))
        return {"status": "ok", **voice_pipeline.full_astra_status()}

    @app.get("/api/voice/state", include_in_schema=False)
    async def companion_voice_state(request: Request):
        voice_pipeline = getattr(request.app.state, "voice_pipeline", None)
        full_astra = bool(getattr(voice_pipeline, "is_full_astra_active", False)) if voice_pipeline else False
        if not voice_pipeline:
            return {
                "full_astra": False,
                "wake_word": "Astra",
                "state": "IDLE",
                "mode": "command",
                "listening": False,
                "thinking": False,
                "speaking": False,
                "transcript": "",
                "last_query": "",
                "response": "",
                "crux": "",
                "full_response": "",
                "duration": 0.0,
                "turn_id": 0.0,
            }
        state = getattr(voice_pipeline, "state", "IDLE")
        return {
            "state": state,
            "full_astra": full_astra,
            "wake_word": getattr(voice_pipeline, "wake_word", "astra"),
            "mode": getattr(voice_pipeline, "current_mode", "command"),
            "listening": state == "LISTENING",
            "thinking": state in ("THINKING", "TRANSCRIBING"),
            "speaking": state == "SPEAKING",
            "transcript": getattr(voice_pipeline, "_latest_transcript", "") or "",
            "last_query": getattr(voice_pipeline, "_latest_query", "") or "",
            "response": getattr(voice_pipeline, "_latest_response", "") or "",
            "crux": getattr(voice_pipeline, "_latest_crux", "") or "",
            "full_response": getattr(voice_pipeline, "_latest_full_response", "") or "",
            "duration": getattr(voice_pipeline, "_speech_duration", 0.0),
            "turn_id": getattr(voice_pipeline, "_latest_turn_id", 0.0),
        }

    @app.post("/api/tts/system_play", include_in_schema=False)
    async def companion_tts_play(request: Request):
        try:
            payload = await request.json()
        except Exception:
            payload = {}
        text = payload.get("text", "")
        voice_pipeline = getattr(request.app.state, "voice_pipeline", None)
        duration = 1.5
        if voice_pipeline and text:
            await voice_pipeline.speak_text(text, play_audio=True)
            words = text.split()
            duration = max(1.5, len(words) * 0.35)
        return {"status": "ok", "duration": duration}

    # ── Google Calendar Integration Routes ──────────────────────────────────────
    @app.get("/api/integrations/calendar/status", include_in_schema=False)
    async def companion_calendar_status(request: Request):
        cal_svc = getattr(request.app.state, "calendar_service", None)
        if not cal_svc:
            return {"status": "error", "message": "Calendar service not initialized."}
        return await cal_svc.get_status()

    @app.post("/api/integrations/calendar/auth", include_in_schema=False)
    async def companion_calendar_auth(request: Request):
        cal_svc = getattr(request.app.state, "calendar_service", None)
        if not cal_svc:
            return {"status": "error", "message": "Calendar service not initialized."}
        return await cal_svc.auth.start_auth_flow()

    @app.post("/api/integrations/calendar/revoke", include_in_schema=False)
    async def companion_calendar_revoke(request: Request):
        cal_svc = getattr(request.app.state, "calendar_service", None)
        if not cal_svc:
            return {"status": "error", "message": "Calendar service not initialized."}
        return cal_svc.auth.revoke()

    # ── Google Gmail Integration Routes ─────────────────────────────────────────
    @app.get("/api/integrations/gmail/status", include_in_schema=False)
    async def companion_gmail_status(request: Request):
        gmail_svc = getattr(request.app.state, "gmail_service", None)
        if not gmail_svc:
            return {"status": "error", "message": "Gmail service not initialized."}
        return await gmail_svc.get_status()

    @app.post("/api/integrations/gmail/auth", include_in_schema=False)
    async def companion_gmail_auth(request: Request):
        gmail_svc = getattr(request.app.state, "gmail_service", None)
        if not gmail_svc:
            return {"status": "error", "message": "Gmail service not initialized."}
        return await gmail_svc.auth.start_auth_flow()

    @app.get("/api/integrations/gmail/unread", include_in_schema=False)
    async def companion_gmail_unread(request: Request, limit: int = 5):
        gmail_svc = getattr(request.app.state, "gmail_service", None)
        if not gmail_svc:
            return {"status": "error", "message": "Gmail service not initialized."}
        return await gmail_svc.list_unread(limit=limit)

    @app.get("/api/integrations/gmail/recent", include_in_schema=False)
    async def companion_gmail_recent(request: Request, limit: int = 5, query: Optional[str] = None):
        gmail_svc = getattr(request.app.state, "gmail_service", None)
        if not gmail_svc:
            return {"status": "error", "message": "Gmail service not initialized."}
        return await gmail_svc.list_recent(limit=limit, query=query)

    @app.post("/api/integrations/gmail/send", include_in_schema=False)
    async def companion_gmail_send(request: Request):
        gmail_svc = getattr(request.app.state, "gmail_service", None)
        if not gmail_svc:
            return {"status": "error", "message": "Gmail service not initialized."}
        try:
            body = await request.json()
        except Exception:
            body = {}
        to = body.get("to") or body.get("recipient")
        subject = body.get("subject")
        content = body.get("body") or body.get("message")
        return await gmail_svc.send_email(to=to, subject=subject, body=content)

    @app.post("/api/integrations/gmail/revoke", include_in_schema=False)
    async def companion_gmail_revoke(request: Request):
        gmail_svc = getattr(request.app.state, "gmail_service", None)
        if not gmail_svc:
            return {"status": "error", "message": "Gmail service not initialized."}
        return gmail_svc.auth.revoke()

    @app.api_route("/api/hotkey/f12", methods=["GET", "POST"], include_in_schema=False)
    @app.api_route("/api/hotkey/right_ctrl", methods=["GET", "POST"], include_in_schema=False)
    async def companion_hotkey(request: Request):
        state = request.query_params.get("state", "down")
        key = "F12" if "f12" in request.url.path else "Control_R"
        voice_pipeline = getattr(request.app.state, "voice_pipeline", None)
        if voice_pipeline:
            res = await voice_pipeline.handle_hotkey(key, state)
            return res
        return {"status": "ok"}

    @app.api_route("/api/hotkey/right_alt", methods=["GET", "POST"], include_in_schema=False)
    async def companion_hotkey_alt(request: Request):
        state = request.query_params.get("state", "down")
        voice_pipeline = getattr(request.app.state, "voice_pipeline", None)
        if voice_pipeline:
            res = await voice_pipeline.handle_hotkey("Alt_R", state)
            return res
        return {"status": "ok"}

    @app.post("/api/overlay/workspace_mode", include_in_schema=False)
    async def companion_workspace_mode(request: Request):
        try:
            payload = await request.json()
        except Exception:
            payload = {}
        only_s = bool(payload.get("only_s", False))
        import subprocess
        if only_s:
            cmd = """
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
            cmd = """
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
        subprocess.Popen(["hyprctl", "repl", cmd], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return {"status": "ok", "only_s": only_s}

    @app.get("/api/action/read_active_text", include_in_schema=False)
    async def companion_read_active_text(request: Request):
        screen_engine = getattr(request.app.state, "screen_engine", None)
        text = ""
        if screen_engine:
            latest = screen_engine.get_latest_context()
            if latest and not latest.is_sensitive:
                text = latest.extracted_text
        return {"status": "ok", "text": text}

    @app.post("/api/action/copy_text", include_in_schema=False)
    async def companion_copy_text(request: Request):
        try:
            payload = await request.json()
        except Exception:
            payload = {}
        text = payload.get("text", "")
        if text:
            import subprocess
            subprocess.Popen(["wl-copy", text], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return {"status": "ok"}

    # --------------------------------------------------------------------------
    # Nixi Feature Suite Endpoints (To-Dos, Water, Shelf, Caffeine, Glance)
    # --------------------------------------------------------------------------
    @app.get("/api/nixi/todos", include_in_schema=False)
    async def nixi_get_todos(request: Request):
        service: NixiService = request.app.state.nixi_service
        return {"todos": service.get_todos()}

    @app.post("/api/nixi/todos", include_in_schema=False)
    async def nixi_add_todo(request: Request):
        try:
            payload = await request.json()
        except Exception:
            payload = {}
        title = payload.get("title", "").strip()
        if not title:
            return {"status": "error", "message": "Title required"}
        service: NixiService = request.app.state.nixi_service
        item = service.add_todo(title)
        return {"status": "ok", "item": item}

    @app.post("/api/nixi/todos/{item_id}/toggle", include_in_schema=False)
    async def nixi_toggle_todo(item_id: int, request: Request):
        service: NixiService = request.app.state.nixi_service
        item = service.toggle_todo(item_id)
        if item:
            return {"status": "ok", "item": item}
        return {"status": "error", "message": "Item not found"}

    @app.delete("/api/nixi/todos/{item_id}", include_in_schema=False)
    async def nixi_delete_todo(item_id: int, request: Request):
        service: NixiService = request.app.state.nixi_service
        success = service.delete_todo(item_id)
        return {"status": "ok" if success else "error"}

    @app.get("/api/nixi/water", include_in_schema=False)
    async def nixi_get_water(request: Request):
        service: NixiService = request.app.state.nixi_service
        return service.get_water()

    @app.post("/api/nixi/water/log", include_in_schema=False)
    async def nixi_log_water(request: Request):
        service: NixiService = request.app.state.nixi_service
        return service.log_water()

    @app.get("/api/nixi/shelf", include_in_schema=False)
    async def nixi_get_shelf(request: Request):
        service: NixiService = request.app.state.nixi_service
        return {"files": service.get_shelf_files()}

    @app.post("/api/nixi/shelf", include_in_schema=False)
    async def nixi_add_shelf(request: Request):
        try:
            payload = await request.json()
        except Exception:
            payload = {}
        file_path = payload.get("path", "").strip()
        filename = payload.get("name")
        if not file_path:
            return {"status": "error", "message": "Path required"}
        service: NixiService = request.app.state.nixi_service
        item = service.add_to_shelf(file_path, filename)
        return {"status": "ok", "item": item}

    @app.delete("/api/nixi/shelf/{item_id}", include_in_schema=False)
    async def nixi_delete_shelf(item_id: int, request: Request):
        service: NixiService = request.app.state.nixi_service
        success = service.remove_from_shelf(item_id)
        return {"status": "ok" if success else "error"}

    @app.get("/api/nixi/caffeine", include_in_schema=False)
    async def nixi_get_caffeine(request: Request):
        service: NixiService = request.app.state.nixi_service
        return service.get_caffeine_status()

    @app.post("/api/nixi/caffeine", include_in_schema=False)
    async def nixi_set_caffeine(request: Request):
        try:
            payload = await request.json()
        except Exception:
            payload = {}
        minutes = int(payload.get("minutes", 60))
        enable = bool(payload.get("enable", True))
        service: NixiService = request.app.state.nixi_service
        return service.set_caffeine(minutes, enable)

    @app.get("/api/nixi/system_glance", include_in_schema=False)
    async def nixi_system_glance(request: Request):
        service: NixiService = request.app.state.nixi_service
        return service.get_system_glance()

    @app.post("/api/nixi/system_control", include_in_schema=False)
    async def nixi_system_control(request: Request):
        try:
            payload = await request.json()
        except Exception:
            payload = {}
        control = payload.get("control")
        value = payload.get("value")
        import shutil, subprocess
        if control == "volume" and shutil.which("wpctl"):
            subprocess.run(["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", f"{int(value)}%"], check=False)
        elif control == "brightness" and shutil.which("brightnessctl"):
            subprocess.run(["brightnessctl", "s", f"{int(value)}%"], check=False)
        service: NixiService = request.app.state.nixi_service
        return service.get_system_glance()

    # --------------------------------------------------------------------------
    # Timers & Reminders (Nixi timer engine)
    # --------------------------------------------------------------------------
    @app.get("/api/nixi/timers", include_in_schema=False)
    async def nixi_get_timers(request: Request):
        service: NixiService = request.app.state.nixi_service
        return {"timers": service.list_timers()}

    @app.post("/api/nixi/timers", include_in_schema=False)
    async def nixi_start_timer(request: Request):
        try:
            payload = await request.json()
        except Exception:
            payload = {}
        seconds = payload.get("seconds")
        if seconds is None and payload.get("minutes") is not None:
            seconds = float(payload["minutes"]) * 60
        label = (payload.get("label") or "Timer").strip() or "Timer"
        kind = payload.get("kind") or "timer"
        service: NixiService = request.app.state.nixi_service
        item = service.start_timer(seconds or 300, label, kind)
        return {"status": "ok", "timer": item}

    @app.delete("/api/nixi/timers/{timer_id}", include_in_schema=False)
    async def nixi_cancel_timer(timer_id: str, request: Request):
        service: NixiService = request.app.state.nixi_service
        success = service.cancel_timer(timer_id)
        return {"status": "ok" if success else "error"}

    @app.get("/api/nixi/alerts", include_in_schema=False)
    async def nixi_get_last_alert(request: Request):
        service: NixiService = request.app.state.nixi_service
        return {"alert": service.get_last_alert()}

    # --------------------------------------------------------------------------
    # Smart Notification Endpoints
    # --------------------------------------------------------------------------
    @app.get("/api/notifications", include_in_schema=False)
    async def get_notifications(
        request: Request,
        limit: int = 20,
        unread_only: bool = False,
        priority: Optional[str] = None,
        category: Optional[str] = None,
    ):
        manager = getattr(request.app.state, "notification_manager", None)
        if not manager:
            return {"status": "error", "message": "Notification manager not initialized."}
        items = manager.list_notifications(
            limit=limit,
            unread_only=unread_only,
            priority=priority,
            category=category,
        )
        return {"status": "success", "count": len(items), "notifications": items}

    @app.post("/api/notifications", include_in_schema=False)
    async def post_notification(request: Request):
        manager = getattr(request.app.state, "notification_manager", None)
        if not manager:
            return {"status": "error", "message": "Notification manager not initialized."}
        try:
            body = await request.json()
        except Exception:
            body = {}
        return await manager.send_notification(
            title=body.get("title", ""),
            body=body.get("body", ""),
            priority=body.get("priority"),
            target=body.get("target"),
            category=body.get("category", "general"),
            force_delivery=body.get("force_delivery", False),
            announce_voice=body.get("announce_voice", False),
            icon=body.get("icon", "dialog-information"),
        )

    @app.post("/api/notifications/{notification_id}/read", include_in_schema=False)
    async def mark_notification_read(notification_id: str, request: Request):
        manager = getattr(request.app.state, "notification_manager", None)
        if not manager:
            return {"status": "error", "message": "Notification manager not initialized."}
        return manager.mark_as_read(notification_id)

    @app.delete("/api/notifications", include_in_schema=False)
    async def clear_notifications(request: Request):
        manager = getattr(request.app.state, "notification_manager", None)
        if not manager:
            return {"status": "error", "message": "Notification manager not initialized."}
        return manager.clear_history()

    @app.get("/api/notifications/status", include_in_schema=False)
    async def notification_status(request: Request):
        manager = getattr(request.app.state, "notification_manager", None)
        if not manager:
            return {"status": "error", "message": "Notification manager not initialized."}
        return manager.get_status()

    @app.post("/api/notifications/quiet_hours", include_in_schema=False)
    async def set_quiet_hours(request: Request):
        manager = getattr(request.app.state, "notification_manager", None)
        if not manager:
            return {"status": "error", "message": "Notification manager not initialized."}
        try:
            body = await request.json()
        except Exception:
            body = {}
        return manager.set_quiet_hours(
            enabled=body.get("enabled"),
            start_time=body.get("start_time"),
            end_time=body.get("end_time"),
        )

    # --------------------------------------------------------------------------
    # Daily Briefing Endpoints
    # --------------------------------------------------------------------------
    @app.get("/api/briefing", include_in_schema=False)
    async def get_daily_briefing(request: Request, format: str = "markdown"):
        service = getattr(request.app.state, "briefing_service", None)
        if not service:
            return {"status": "error", "message": "Daily briefing service not initialized."}
        briefing = await service.compile_briefing()
        if format.lower() == "spoken":
            return {"status": "success", "format": "spoken", "summary": briefing["spoken"]}
        elif format.lower() == "json":
            return {"status": "success", "format": "json", "data": briefing["data"]}
        return {"status": "success", "format": "markdown", "summary": briefing["markdown"], "spoken": briefing["spoken"]}

    @app.post("/api/briefing/schedule", include_in_schema=False)
    async def configure_briefing_schedule(request: Request):
        service = getattr(request.app.state, "briefing_service", None)
        if not service:
            return {"status": "error", "message": "Daily briefing service not initialized."}
        try:
            body = await request.json()
        except Exception:
            body = {}
        return service.set_schedule(
            enabled=body.get("enabled"),
            schedule_time=body.get("schedule_time"),
            auto_announce=body.get("auto_announce"),
        )

    @app.get("/api/briefing/status", include_in_schema=False)
    async def briefing_schedule_status(request: Request):
        service = getattr(request.app.state, "briefing_service", None)
        if not service:
            return {"status": "error", "message": "Daily briefing service not initialized."}
        return service.get_schedule_status()

    # --------------------------------------------------------------------------
    # Web Research Endpoints
    # --------------------------------------------------------------------------
    @app.get("/api/research/search", include_in_schema=False)
    async def research_search(query: str, request: Request, limit: int = 5):
        service = getattr(request.app.state, "research_service", None)
        if not service:
            return {"status": "error", "message": "Research service not initialized."}
        return await service.search(query=query, max_results=limit)

    @app.get("/api/research/read", include_in_schema=False)
    async def research_read_page(url: str, request: Request, max_length: int = 4000):
        service = getattr(request.app.state, "research_service", None)
        if not service:
            return {"status": "error", "message": "Research service not initialized."}
        return await service.read_page(url=url, max_length=max_length)

    @app.post("/api/research", include_in_schema=False)
    async def run_web_research(request: Request):
        service = getattr(request.app.state, "research_service", None)
        if not service:
            return {"status": "error", "message": "Research service not initialized."}
        try:
            body = await request.json()
        except Exception:
            body = {}
        return await service.research(
            query=body.get("query", ""),
            max_sources=int(body.get("max_sources", 3)),
            save_to_memory=bool(body.get("save_to_memory", False)),
        )

    # --------------------------------------------------------------------------
    # Desktop & Hyprland Endpoints
    # --------------------------------------------------------------------------
    @app.get("/api/desktop/windows", include_in_schema=False)
    async def get_desktop_windows(request: Request):
        actuators = getattr(request.app.state, "actuators", None)
        if not actuators or not hasattr(actuators, "hyprland"):
            return {"status": "error", "message": "Hyprland actuator not initialized."}
        try:
            active = await actuators.hyprland.execute("hyprland_control", {"action": "get_active_window"})
            all_win = await actuators.hyprland.execute("hyprland_control", {"action": "list_windows"})
            return {
                "status": "success",
                "active_window": active.get("active_window", {}),
                "windows": all_win.get("windows", []),
                "count": all_win.get("count", 0),
            }
        except Exception as e:
            return {"status": "error", "message": str(e)}

    @app.post("/api/desktop/action", include_in_schema=False)
    async def execute_desktop_action(request: Request):
        actuators = getattr(request.app.state, "actuators", None)
        if not actuators or not hasattr(actuators, "hyprland"):
            return {"status": "error", "message": "Hyprland actuator not initialized."}
        try:
            body = await request.json()
        except Exception:
            body = {}
        return await actuators.hyprland.execute("hyprland_control", body)

    # --------------------------------------------------------------------------
    # MPRIS Media Control Endpoints
    # --------------------------------------------------------------------------
    @app.get("/api/media/status", include_in_schema=False)
    async def get_media_status(request: Request):
        actuators = getattr(request.app.state, "actuators", None)
        if not actuators or not hasattr(actuators, "system"):
            return {"status": "error", "message": "System actuator not initialized."}
        try:
            return await actuators.system.execute("linux_media_control", {"subsystem": "media", "action": "status"})
        except Exception as e:
            return {"status": "error", "message": str(e)}

    @app.post("/api/media/control", include_in_schema=False)
    async def execute_media_control(request: Request):
        actuators = getattr(request.app.state, "actuators", None)
        if not actuators or not hasattr(actuators, "system"):
            return {"status": "error", "message": "System actuator not initialized."}
        try:
            body = await request.json()
        except Exception:
            body = {}
        action = body.get("action", "play_pause")
        return await actuators.system.execute("linux_media_control", {"subsystem": "media", "action": action})

    # --------------------------------------------------------------------------
    # Personal Memory & Notes Endpoints
    # --------------------------------------------------------------------------
    @app.get("/api/memory/notes", include_in_schema=False)
    async def get_memory_notes(request: Request, limit: int = 20):
        lifecycle = getattr(request.app.state, "lifecycle", None)
        if not lifecycle or not lifecycle.memory_service:
            return {"status": "error", "notes": [], "message": "Memory service not initialized."}
        try:
            notes = await lifecycle.memory_service.list_notes(limit=limit)
            return {"status": "success", "count": len(notes), "notes": notes}
        except Exception as e:
            return {"status": "error", "notes": [], "message": str(e)}

    @app.post("/api/memory/notes", include_in_schema=False)
    async def add_memory_note(request: Request):
        lifecycle = getattr(request.app.state, "lifecycle", None)
        if not lifecycle or not lifecycle.memory_service:
            return {"status": "error", "message": "Memory service not initialized."}
        try:
            body = await request.json()
        except Exception:
            body = {}
        title = (body.get("title") or body.get("key") or "Untitled Note").strip()
        content = (body.get("content") or "").strip()
        if not content:
            return {"status": "error", "message": "Note content cannot be empty."}
        res = await lifecycle.memory_service.save_note(title=title, content=content)
        note_id = getattr(res, "id", None) or (res.get("id") if isinstance(res, dict) else None)
        return {"status": "success", "id": note_id, "title": title}

    @app.delete("/api/memory/notes/{note_id}", include_in_schema=False)
    async def delete_memory_note(note_id: str, request: Request):
        lifecycle = getattr(request.app.state, "lifecycle", None)
        if not lifecycle or not lifecycle.memory_service:
            return {"status": "error", "message": "Memory service not initialized."}
        deleted = await lifecycle.memory_service.delete_fact(note_id)
        return {"status": "success" if deleted else "not_found", "deleted": deleted}

    # --------------------------------------------------------------------------
    # File Intelligence Endpoints
    # --------------------------------------------------------------------------
    @app.get("/api/files/search", include_in_schema=False)
    async def search_files_api(query: str, request: Request, search_content: bool = False, extension: Optional[str] = None, limit: int = 15):
        actuators = getattr(request.app.state, "actuators", None)
        if not actuators or not hasattr(actuators, "filesystem"):
            return {"status": "error", "matches": [], "message": "Filesystem actuator not initialized."}
        try:
            return await actuators.filesystem.execute("file_search", {
                "query": query,
                "search_content": search_content,
                "extension": extension,
                "max_results": limit,
            })
        except Exception as e:
            return {"status": "error", "matches": [], "message": str(e)}

    # --------------------------------------------------------------------------
    # Companion (floating notch) process control
    # --------------------------------------------------------------------------
    @app.get("/api/overlay/status", include_in_schema=False)
    async def overlay_status():
        return {"running": _astra_overlay_running()}

    @app.post("/api/overlay/toggle", include_in_schema=False)
    async def overlay_toggle(request: Request):
        try:
            payload = await request.json()
        except Exception:
            payload = {}
        enable = payload.get("enable")
        if enable is None:
            enable = not _astra_overlay_running()
        if bool(enable):
            _start_astra_overlay()
        else:
            _stop_astra_overlay()
        return {"status": "ok", "enabled": bool(enable), "running": _astra_overlay_running()}

    # Serve static frontend companion assets
    from pathlib import Path
    from fastapi.responses import FileResponse
    from fastapi.staticfiles import StaticFiles

    static_dir = Path(__file__).resolve().parent.parent / "communication" / "static"
    if static_dir.exists():
        app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

        @app.get("/companion.html", include_in_schema=False)
        async def companion_html():
            return FileResponse(
                static_dir / "companion.html",
                headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
            )

        @app.get("/companion.js", include_in_schema=False)
        async def companion_js():
            return FileResponse(
                static_dir / "companion.js",
                headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
            )

        @app.get("/companion.css", include_in_schema=False)
        async def companion_css():
            return FileResponse(
                static_dir / "companion.css",
                headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
            )

    return app
