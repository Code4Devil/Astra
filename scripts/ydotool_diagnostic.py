#!/usr/bin/env python3
"""Standalone, read-only-first diagnostic for the ydotool input backend.

Usage:
    python scripts/ydotool_diagnostic.py            # checks only
    python scripts/ydotool_diagnostic.py --send-test # one harmless action, asks first

Never sends real input unless --send-test is given AND the user types YES.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from astra.computer_control.ydotool_backend import YdotoolBackend


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--send-test", action="store_true", help="Send one harmless key press after confirmation.")
    args = parser.parse_args()

    backend = YdotoolBackend()
    print("=== ydotool backend validation ===")
    print(backend.validate())

    if not args.send_test:
        print("\nNo input sent. Re-run with --send-test for a single harmless action.")
        return 0

    if not backend.daemon_available():
        print("Daemon unavailable; cannot send test input.")
        return 1

    answer = input("Type YES to send a single harmless 'space' key press: ").strip()
    if answer != "YES":
        print("Aborted; no input sent.")
        return 0

    try:
        result = await backend.press_key("space")
        print("result:", result)
    except Exception as exc:
        print("error:", exc)
        await backend.emergency_release_all()
    finally:
        await backend.emergency_release_all()
    print("Recovery: run this script again or call emergency_release_all() if a key stays held.")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
PY