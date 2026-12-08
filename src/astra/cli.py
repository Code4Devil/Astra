"""
Command Line Interface (CLI) for Astra Personal AI Operating Runtime.
Supports synchronous and asynchronous execution, local LLM orchestration, and the Text-Eye Web UI.
"""

import argparse
import asyncio
import json
import os
import subprocess
import sys
import webbrowser
from typing import List, Optional

from astra import __version__
from astra.models.schemas import UserConfirmationRequest


def cli_confirmation_callback(request: UserConfirmationRequest) -> bool:
    """CLI user confirmation prompt for Level 2 actions."""
    print("\n[SECURITY WARNING - LEVEL 2 CLEARANCE REQUIRED]")
    print(f"Action: {request.capability_name}.{request.action_name}")
    print(f"Description: {request.description}")
    response = input("Do you grant approval to execute this action? (y/N): ").strip().lower()
    return response == 'y'


def main(args: Optional[List[str]] = None) -> None:
    parser = argparse.ArgumentParser(prog="astra", description="Astra: Personal AI Operating Layer and Runtime")
    parser.add_argument("--version", "-v", action="version", version=f"Astra v{__version__}")

    subparsers = parser.add_subparsers(dest="command", help="Available subcommands")

    # Command: run
    run_parser = subparsers.add_parser("run", help="Execute a natural language request")
    run_parser.add_argument("query", nargs="+", help="Natural language request for Astra")
    run_parser.add_argument("--auto-approve", action="store_true", help="Auto approve Level 2 security actions")
    run_parser.add_argument("--async-mode", action="store_true", help="Execute via Asynchronous Astra Engine")

    # Command: ui (Text-Eye Web Interface)
    ui_parser = subparsers.add_parser("ui", help="Launch the Kinetic Text Eye Web UI")
    ui_parser.add_argument("--host", default="127.0.0.1", help="Host interface (default: 127.0.0.1)")
    ui_parser.add_argument("--port", type=int, default=8765, help="Port (default: 8765)")
    ui_parser.add_argument("--no-browser", action="store_true", help="Do not automatically launch browser")

    # Command: float / companion (Native Floating Desktop Overlay Software)
    float_parser = subparsers.add_parser("float", aliases=["companion"], help="Launch the Native Floating Desktop Companion")
    float_parser.add_argument("--host", default="127.0.0.1", help="Host interface (default: 127.0.0.1)")
    float_parser.add_argument("--port", type=int, default=8765, help="Port (default: 8765)")
    float_parser.add_argument("--silent", "-s", action="store_true", help="Launch silently without audio greeting")

    # Command: daemon (Astra 2.0 Background AI Daemon)
    daemon_parser = subparsers.add_parser("daemon", help="Manage background Astra 2.0 daemon")
    daemon_sub = daemon_parser.add_subparsers(dest="daemon_action", help="Daemon sub-actions")
    run_daemon_cmd = daemon_sub.add_parser("run", help="Run the Astra 2.0 daemon")
    run_daemon_cmd.add_argument("--host", default=None, help="Host to bind to (default: 127.0.0.1)")
    run_daemon_cmd.add_argument("--port", type=int, default=None, help="Port to bind to (default: 8765)")
    run_daemon_cmd.add_argument("--log-level", default=None, help="Log level (default: INFO)")

    # Command: llm
    llm_parser = subparsers.add_parser("llm", help="Manage and configure local LLM (Ollama)")
    llm_sub = llm_parser.add_subparsers(dest="llm_action", help="LLM sub-actions")

    llm_sub.add_parser("status", help="Inspect local LLM service & installed models")
    llm_sub.add_parser("setup", help="Run local LLM setup wizard script")

    pull_parser = llm_sub.add_parser("pull", help="Download/pull a model from Ollama")
    pull_parser.add_argument("model", help="Model name (e.g. qwen2.5:3b, llama3.2:3b)")

    test_parser = llm_sub.add_parser("test", help="Test prompt generation on local LLM")
    test_parser.add_argument("prompt", nargs="?", default="Explain quantum computing in one sentence", help="Test prompt")

    # Command: spotify (link the real Spotify account and inspect playback)
    spotify_parser = subparsers.add_parser("spotify", help="Link Spotify once and inspect playback")
    spotify_sub = spotify_parser.add_subparsers(dest="spotify_action", help="Spotify sub-actions")
    spotify_sub.add_parser("login", help="Link your Spotify account once (Authorization Code + PKCE)")
    spotify_sub.add_parser("status", help="Inspect the Spotify link and current playback")
    spotify_sub.add_parser("logout", help="Remove the stored Spotify tokens")

    # Command: access (grant or revoke full system access)
    access_parser = subparsers.add_parser("access", help="Grant, revoke, or inspect full system access")
    access_sub = access_parser.add_subparsers(dest="access_action", help="Access sub-actions")
    access_sub.add_parser("on", help="Grant Astra full access to this PC (any folder, any command)")
    access_sub.add_parser("off", help="Revoke full system access")
    access_sub.add_parser("status", help="Show whether full system access is enabled")

    # Command: status
    subparsers.add_parser("status", help="Display system status and configuration")

    # Command: capabilities
    subparsers.add_parser("capabilities", help="List all registered capabilities")

    # Command: phone (KDE Connect / Android Phone status & actions)
    phone_parser = subparsers.add_parser("phone", help="Manage and inspect Android phone integration")
    phone_sub = phone_parser.add_subparsers(dest="phone_action", help="Phone sub-actions")
    phone_sub.add_parser("status", help="Inspect connected phone status, reachability, and battery")
    phone_sub.add_parser("ring", help="Ring phone to help locate it")
    phone_sub.add_parser("contacts", help="List synchronized phone contacts")
    phone_sub.add_parser("sms", help="List recent SMS messages")

    # Command: memory
    mem_parser = subparsers.add_parser("memory", help="Inspect memory records")
    mem_parser.add_argument("--tier", choices=["profile", "working", "project", "long_term", "execution"], default="execution")

    parsed_args = parser.parse_args(args)

    if not parsed_args.command:
        parser.print_help()
        sys.exit(0)

    if parsed_args.command == "status":
        from astra.brain.llm import get_llm_client
        from astra.config.config import get_config
        config = get_config()
        llm = get_llm_client()
        llm_online = llm.is_available()
        print("--- Astra Personal AI Runtime Status ---")
        print(f"Version: {__version__}")
        print(f"Environment: {config.environment}")
        print(f"Data Dir: {config.data_dir}")
        print(f"Database Path: {config.db_path}")
        print(f"Default Deterministic Model: {config.default_model}")
        print(f"Local LLM Provider: {config.llm_provider} ({config.ollama_base_url})")
        print(f"Local LLM Status: {'ONLINE' if llm_online else 'OFFLINE (Running Deterministic Fallback)'}")
        if llm_online:
            print(f"Configured Model: {config.ollama_model}")
            print(f"Installed Models: {', '.join(llm.list_models()) or 'None'}")
        print("System Status: Active & Operational")

    elif parsed_args.command == "capabilities":
        from astra.runtime.engine import AstraEngine
        engine = AstraEngine()
        print("--- Registered Astra Capabilities ---")
        for name, cap in engine.capability_registry.list_all().items():
            print(f"- {name}: Class {cap.__class__.__name__}")

    elif parsed_args.command == "run":
        raw_query = " ".join(parsed_args.query)
        callback = (lambda r: True) if parsed_args.auto_approve else cli_confirmation_callback

        if parsed_args.async_mode:
            from astra.runtime.async_engine import AsyncAstraEngine
            async def _run_async():
                async_engine = AsyncAstraEngine(confirmation_callback=callback)
                res = await async_engine.execute_request_async(raw_query)
                print("\n--- Astra Async Execution Summary ---")
                print(json.dumps(res, indent=2))
            asyncio.run(_run_async())
        else:
            from astra.runtime.engine import AstraEngine
            engine = AstraEngine(confirmation_callback=callback)
            res = engine.execute_request(raw_query)
            print("\n--- Astra Execution Summary ---")
            print(json.dumps(res, indent=2))

    elif parsed_args.command == "memory":
        from astra.runtime.engine import AstraEngine
        engine = AstraEngine()
        items = engine.memory_manager.list_memories(category=parsed_args.tier, limit=10)
        print(f"--- Astra Memory Tier: {parsed_args.tier} ({len(items)} records) ---")
        for idx, item in enumerate(items, 1):
            print(f"{idx}. [{item.timestamp.strftime('%Y-%m-%d %H:%M:%S')}] Key: {item.key} | Content: {item.content}")

    elif parsed_args.command == "llm":
        from astra.brain.llm import get_llm_client
        from astra.config.config import get_config
        config = get_config()
        llm = get_llm_client()
        action = parsed_args.llm_action or "status"

        if action == "status":
            online = llm.is_available()
            print("--- Local LLM Status (Ollama) ---")
            print(f"Endpoint: {llm.base_url}")
            print(f"Status: {'ONLINE' if online else 'OFFLINE'}")
            print(f"Configured Model: {config.ollama_model}")
            if online:
                models = llm.list_models()
                print(f"Downloaded Models ({len(models)}): {', '.join(models) if models else 'No models downloaded'}")
            else:
                print("Tip: Start Ollama with 'ollama serve' or run 'astra llm setup'")

        elif action == "setup":
            script_path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "scripts", "setup_llm.sh")
            if os.path.exists(script_path):
                subprocess.run(["bash", script_path])
            else:
                print(f"Setup script not found at {script_path}")

        elif action == "pull":
            model = parsed_args.model
            print(f"Starting pull for model '{model}'...")
            if not llm.is_available():
                print("Error: Ollama server is not running on", llm.base_url)
                sys.exit(1)

            def _on_progress(chunk: dict):
                status = chunk.get("status", "")
                completed = chunk.get("completed", 0)
                total = chunk.get("total", 0)
                if total > 0:
                    pct = (completed / total) * 100
                    print(f"\rProgress: {status} [{pct:.1f}%]", end="", flush=True)
                else:
                    print(f"\rStatus: {status}", end="", flush=True)

            success = llm.pull_model(model, progress_callback=_on_progress)
            print()
            if success:
                print(f"Model '{model}' downloaded and ready.")
            else:
                print(f"Failed to pull model '{model}'.")

        elif action == "test":
            prompt = parsed_args.prompt
            print(f"Testing Local LLM with prompt: '{prompt}'...")
            if not llm.is_available():
                print("Local LLM is offline. Astra will use deterministic reasoning engine.")
                sys.exit(0)

            async def _do_test():
                messages = [{"role": "user", "content": prompt}]
                print("Response: ", end="", flush=True)
                async for tok in llm.stream_chat_async(messages):
                    print(tok, end="", flush=True)
                print()

            asyncio.run(_do_test())

    elif parsed_args.command == "ui":
        host = parsed_args.host
        port = parsed_args.port
        url = f"http://{host}:{port}"
        print("====================================================")
        print("    Starting Astra Kinetic Text Eye Interface       ")
        print("====================================================")
        print(f"URL: {url}")
        print("Press Ctrl+C to terminate.")

        if not parsed_args.no_browser:
            try:
                webbrowser.open(url)
            except Exception:
                pass

        async def _run_ui():
            from astra.communication.server import AsyncGUIServer
            server = AsyncGUIServer(host=host, port=port)
            await server.start()
            try:
                while True:
                    await asyncio.sleep(3600)
            except (asyncio.CancelledError, KeyboardInterrupt):
                await server.stop()

        try:
            asyncio.run(_run_ui())
        except KeyboardInterrupt:
            print("\nAstra UI server stopped.")

    elif parsed_args.command in ("float", "companion"):
        from astra.overlay.companion_app import run_companion
        try:
            run_companion(host=parsed_args.host, port=parsed_args.port, silent=parsed_args.silent)
        except KeyboardInterrupt:
            print("\nAstra Companion stopped.")

    elif parsed_args.command == "daemon":
        from astra.daemon import run_daemon
        host = getattr(parsed_args, "host", None)
        port = getattr(parsed_args, "port", None)
        log_level = getattr(parsed_args, "log_level", None)
        try:
            run_daemon(host=host, port=port, log_level=log_level)
        except KeyboardInterrupt:
            print("\nAstra 2.0 daemon stopped.")

    elif parsed_args.command == "access":
        from astra.config.settings import FULL_ACCESS_MARKER_NAME
        from astra.config.xdg import get_config_dir

        marker = get_config_dir() / FULL_ACCESS_MARKER_NAME
        access_action = parsed_args.access_action or "status"

        if access_action == "on":
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.write_text("Full system access granted for Astra.\n", encoding="utf-8")
            print("Full system access: ON")
            print("Astra can now read, write, and run anything on this PC without extra confirmation.")
            print("Run 'astra access off' to revoke it.")
        elif access_action == "off":
            marker.unlink(missing_ok=True)
            print("Full system access: OFF")
        else:
            print(f"Full system access: {'ON' if marker.exists() else 'OFF'}")

    elif parsed_args.command == "spotify":
        from astra.integrations.spotify.auth import SpotifyAuth
        from astra.integrations.spotify.client import SpotifyClient

        auth = SpotifyAuth()
        spotify_action = parsed_args.spotify_action or "status"

        if spotify_action == "login":
            print("--- Spotify Login ---")
            print("One-time setup: create a free app at https://developer.spotify.com/dashboard")
            print(f"and add this exact Redirect URI: {auth.settings.redirect_uri}")
            if not auth.client_id:
                print(
                    "Then set the app's Client ID with ASTRA_SPOTIFY_CLIENT_ID "
                    "or spotify.client_id in ~/.config/astra/config.yaml."
                )
            result = asyncio.run(auth.login())
            print(result.get("message", result))

        elif spotify_action == "logout":
            removed = auth.logout()
            print("Spotify tokens removed." if removed else "No stored Spotify tokens found.")

        else:
            async def _spotify_status():
                client = SpotifyClient(auth=auth)
                print("--- Spotify Status ---")
                print(f"Linked: {'YES' if auth.is_authenticated() else 'NO'}")
                print(f"Client ID configured: {'YES' if auth.client_id else 'NO'}")
                if not auth.is_authenticated():
                    print("Run 'astra spotify login' once to enable exact playback, queue, and likes.")
                    return
                try:
                    devices = await client.list_devices()
                    names = [str(d.get("name") or "?") for d in devices]
                    print(f"Devices: {', '.join(names) if names else 'none active'}")
                    current = await client.currently_playing()
                    if current:
                        print(f"Now playing: {current['name']} by {current.get('artist', '')}")
                    else:
                        print("Now playing: nothing")
                except Exception as e:
                    print(f"Could not query Spotify: {e}")

            asyncio.run(_spotify_status())

    elif parsed_args.command == "phone":
        from astra.integrations.phone.service import PhoneIntegrationService

        phone_svc = PhoneIntegrationService()
        sub = parsed_args.phone_action or "status"

        async def _do_phone():
            if sub == "status":
                status = await phone_svc.get_status()
                print("--- Android Phone Integration Status ---")
                print(f"Device: {status.get('device_name', 'None')}")
                print(f"Reachable: {'YES' if status.get('is_reachable') else 'NO'}")
                print(f"Summary: {status.get('summary', status.get('message', ''))}")
                if "battery" in status and status["battery"].get("status") == "success":
                    print(f"Battery: {status['battery'].get('charge_percent')}% (Charging: {status['battery'].get('is_charging')})")
            elif sub == "ring":
                res = await phone_svc.ring_phone()
                print(res.get("message", res))
            elif sub == "contacts":
                contacts = phone_svc.contacts.list_all()
                print(f"--- Synchronized Contacts ({len(contacts)}) ---")
                for c in contacts:
                    print(f"- {c.get('name')}: {c.get('phone')}")
            elif sub == "sms":
                res = await phone_svc.list_messages(limit=5)
                print("--- Recent SMS Messages ---")
                print(res.get("summary", ""))
                for m in res.get("messages", []):
                    print(f"[{m.get('timestamp') or 'Recent'}] {m.get('sender')}: {m.get('body')}")

        asyncio.run(_do_phone())


if __name__ == "__main__":
    main()
