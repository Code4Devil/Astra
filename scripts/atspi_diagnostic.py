#!/usr/bin/env python3
"""Read-only AT-SPI diagnostic for Astra's computer-control subsystem.

This is a standalone tool: it does not start the Astra daemon, register any
tool, or modify user data. It performs only harmless read-only accessibility
queries and reports the shared-guard state.

Usage::

    NO_AT_BRIDGE=0 python scripts/atspi_diagnostic.py

Exit code is 0 when AT-SPI is available and at least one application is
enumerated, 1 otherwise.
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

# Make the project importable when run from the repo root.
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from astra.computer_control.accessibility import AccessibilityController
from astra.computer_control.orchestrator import ComputerControlStack


async def main() -> int:
    print("=== Astra AT-SPI diagnostic ===")
    print(f"NO_AT_BRIDGE={os.environ.get('NO_AT_BRIDGE')}")
    print(f"DISPLAY={os.environ.get('DISPLAY')}")
    print(f"WAYLAND_DISPLAY={os.environ.get('WAYLAND_DISPLAY')}")
    print(f"XDG_CURRENT_DESKTOP={os.environ.get('XDG_CURRENT_DESKTOP')}")
    print(f"DBUS_SESSION_BUS_ADDRESS={os.environ.get('DBUS_SESSION_BUS_ADDRESS')}")

    print("\n--- D-Bus ---")
    import shutil
    busctl = shutil.which("busctl") or shutil.which("dbus-send")
    print(f"busctl/dbus-send available: {bool(busctl)} ({busctl})")
    try:
        import dbus
        sbus = dbus.SessionBus()
        print("session bus connection: OK")
    except Exception as exc:
        print(f"session bus connection: {exc}")

    print("\n--- screenshot subsystem ---")
    for tool in ("grim", "slurp", "tesseract"):
        path = shutil.which(tool)
        print(f"  {tool}: {'OK (' + path + ')' if path else 'MISSING'}")

    print("\n--- input subsystem ---")
    for tool in ("hyprctl", "ydotool", "wtype"):
        path = shutil.which(tool)
        print(f"  {tool}: {'OK (' + path + ')' if path else 'MISSING'}")
    import os as _os
    socket = _os.environ.get("YDOTOOL_SOCKET") or _os.path.join(
        _os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{_os.getuid()}"), ".ydotool_socket"
    )
    print(f"  ydotool socket: {'present' if _os.path.exists(socket) else 'absent'} ({socket})")
    print(f"  HYPRLAND_INSTANCE_SIGNATURE: {_os.environ.get('HYPRLAND_INSTANCE_SIGNATURE')}")

    stack = ComputerControlStack()
    controller = stack.accessibility

    print("\n--- availability ---")
    print(f"available(): {controller.available()}")
    status = controller.status()
    print(f"status.available: {status.get('available')}")
    print(f"status.error: {status.get('error')}")
    print(f"status.no_at_bridge_env: {status.get('no_at_bridge_env')}")
    print(f"status.hint: {status.get('hint')}")

    if not status.get("available"):
        print("\nAT-SPI is not available in this session; aborting read-only queries.")
        await stack.aclose()
        return 1

    print("\n--- shared guard (before queries) ---")
    print(stack.guard_status())

    print("\n--- applications ---")
    apps_result = await controller.list_applications()
    print(f"status: {apps_result.get('status')}")
    apps = apps_result.get("applications", [])
    print(f"count: {len(apps)}")
    for app in apps:
        print(f"  - {app.get('name')} (pid={app.get('pid')}, children={app.get('children')})")

    if apps:
        first = apps[0]["name"]
        print(f"\n--- snapshot of first app: {first} ---")
        snap = await controller.snapshot(app=first, max_depth=2, max_nodes=50)
        print(f"status: {snap.get('status')}, nodes={snap.get('count')}, truncated={snap.get('truncated')}")
        print(f"has_actions: {snap.get('has_actions')}")

        print(f"\n--- find buttons in {first} ---")
        found = await controller.find(role="button", app=first, limit=5)
        print(f"status: {found.get('status')}, found={found.get('found')}, matches={len(found.get('matches', []))}")
        for m in found.get("matches", [])[:5]:
            print(f"  - {m.get('role')!r} {m.get('name')!r}")

    print("\n--- shared guard (after queries) ---")
    print(stack.guard_status())

    report = await stack.aclose()
    print("\n--- shutdown ---")
    print(report)
    print("\nDone.")
    return 0 if apps else 1


if __name__ == "__main__":
    try:
        rc = asyncio.run(main())
    except KeyboardInterrupt:
        rc = 130
    sys.exit(rc)
