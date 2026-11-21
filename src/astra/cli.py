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
from astra.brain.llm import get_llm_client
from astra.communication.server import AsyncGUIServer
from astra.config.config import get_config
from astra.models.schemas import UserConfirmationRequest
from astra.runtime.async_engine import AsyncAstraEngine
from astra.runtime.engine import AstraEngine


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

    # Command: llm
    llm_parser = subparsers.add_parser("llm", help="Manage and configure local LLM (Ollama)")
    llm_sub = llm_parser.add_subparsers(dest="llm_action", help="LLM sub-actions")

    llm_sub.add_parser("status", help="Inspect local LLM service & installed models")
    llm_sub.add_parser("setup", help="Run local LLM setup wizard script")

    pull_parser = llm_sub.add_parser("pull", help="Download/pull a model from Ollama")
    pull_parser.add_argument("model", help="Model name (e.g. qwen2.5:3b, llama3.2:3b)")

    test_parser = llm_sub.add_parser("test", help="Test prompt generation on local LLM")
    test_parser.add_argument("prompt", nargs="?", default="Explain quantum computing in one sentence", help="Test prompt")

    # Command: status
    subparsers.add_parser("status", help="Display system status and configuration")

    # Command: capabilities
    subparsers.add_parser("capabilities", help="List all registered capabilities")

    # Command: memory
    mem_parser = subparsers.add_parser("memory", help="Inspect memory records")
    mem_parser.add_argument("--tier", choices=["profile", "working", "project", "long_term", "execution"], default="execution")

    parsed_args = parser.parse_args(args)

    if not parsed_args.command:
        parser.print_help()
        sys.exit(0)

    config = get_config()

    if parsed_args.command == "status":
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
        engine = AstraEngine()
        print("--- Registered Astra Capabilities ---")
        for name, cap in engine.capability_registry.list_all().items():
            print(f"- {name}: Class {cap.__class__.__name__}")

    elif parsed_args.command == "run":
        raw_query = " ".join(parsed_args.query)
        callback = (lambda r: True) if parsed_args.auto_approve else cli_confirmation_callback

        if parsed_args.async_mode:
            async def _run_async():
                async_engine = AsyncAstraEngine(confirmation_callback=callback)
                res = await async_engine.execute_request_async(raw_query)
                print("\n--- Astra Async Execution Summary ---")
                print(json.dumps(res, indent=2))
            asyncio.run(_run_async())
        else:
            engine = AstraEngine(confirmation_callback=callback)
            res = engine.execute_request(raw_query)
            print("\n--- Astra Execution Summary ---")
            print(json.dumps(res, indent=2))

    elif parsed_args.command == "memory":
        engine = AstraEngine()
        items = engine.memory_manager.list_memories(category=parsed_args.tier, limit=10)
        print(f"--- Astra Memory Tier: {parsed_args.tier} ({len(items)} records) ---")
        for idx, item in enumerate(items, 1):
            print(f"{idx}. [{item.timestamp.strftime('%Y-%m-%d %H:%M:%S')}] Key: {item.key} | Content: {item.content}")

    elif parsed_args.command == "llm":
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


if __name__ == "__main__":
    main()
