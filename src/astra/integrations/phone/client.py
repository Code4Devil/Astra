"""
KDE Connect Client Interface for Astra 2.0.

Provides hybrid D-Bus (dbus-fast) and CLI (kdeconnect-cli) communication with
the local KDE Connect daemon to interact with paired Android devices.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import subprocess
from typing import Any, Dict, List, Optional

logger = logging.getLogger("astra.integrations.phone.client")


class KDEConnectClient:
    """
    Client managing device detection, reachability, battery reporting,
    and device-level actions via KDE Connect.
    """

    def __init__(self, target_device_id: Optional[str] = None) -> None:
        self.target_device_id = target_device_id
        self._cached_devices: List[Dict[str, Any]] = []

    def is_cli_available(self) -> bool:
        """Checks if kdeconnect-cli is available on the system."""
        return shutil.which("kdeconnect-cli") is not None

    async def check_daemon_health(self) -> Dict[str, Any]:
        """
        Checks if the KDE Connect daemon (kdeconnectd) is reachable.
        Returns health status dict.
        """
        cli = shutil.which("kdeconnect-cli")
        if not cli:
            return {
                "installed": False,
                "running": False,
                "message": "kdeconnect-cli binary not found in PATH.",
            }

        # Test running kdeconnect-cli -l
        try:
            loop = asyncio.get_running_loop()
            proc = await loop.run_in_executor(
                None,
                lambda: subprocess.run(
                    [cli, "-l"],
                    capture_output=True,
                    text=True,
                    timeout=4.0,
                    check=False,
                ),
            )
            if proc.returncode == 0:
                return {
                    "installed": True,
                    "running": True,
                    "message": "KDE Connect daemon is running and reachable.",
                }
            stderr = proc.stderr.strip()
            if "Not connected to D-Bus" in stderr or "error activating" in stderr:
                return {
                    "installed": True,
                    "running": False,
                    "message": "kdeconnectd is not running or D-Bus session bus is unavailable.",
                }
            return {
                "installed": True,
                "running": False,
                "message": stderr or f"Process exited with code {proc.returncode}",
            }
        except Exception as e:
            logger.debug("KDE Connect health check failed: %s", e)
            return {
                "installed": True,
                "running": False,
                "message": str(e),
            }

    async def list_devices(self) -> List[Dict[str, Any]]:
        """
        Lists all paired and available Android devices via kdeconnect-cli.
        Returns list of device dictionaries:
        [{"id": "...", "name": "...", "is_reachable": bool, "is_paired": bool}]
        """
        cli = shutil.which("kdeconnect-cli")
        if not cli:
            return []

        loop = asyncio.get_running_loop()
        try:
            # Query all paired devices
            proc_all = await loop.run_in_executor(
                None,
                lambda: subprocess.run(
                    [cli, "-l"],
                    capture_output=True,
                    text=True,
                    timeout=5.0,
                    check=False,
                ),
            )
            # Query currently reachable/available devices
            proc_avail = await loop.run_in_executor(
                None,
                lambda: subprocess.run(
                    [cli, "-a"],
                    capture_output=True,
                    text=True,
                    timeout=5.0,
                    check=False,
                ),
            )

            available_ids = set()
            if proc_avail.returncode == 0:
                for line in proc_avail.stdout.splitlines():
                    # Format: "- DeviceName: <id> (paired and reachable)"
                    # or "- DeviceName: <id> (reachable)"
                    line = line.strip()
                    if line.startswith("- "):
                        parts = line[2:].split(":")
                        if len(parts) >= 2:
                            dev_id_part = parts[1].strip().split()[0]
                            available_ids.add(dev_id_part)

            devices: List[Dict[str, Any]] = []
            if proc_all.returncode == 0:
                for line in proc_all.stdout.splitlines():
                    line = line.strip()
                    if line.startswith("- "):
                        # e.g., "- Pixel 7: 12345abcde (paired)"
                        dev_info = line[2:]
                        if ":" in dev_info:
                            name, rest = dev_info.split(":", 1)
                            name = name.strip()
                            dev_id = rest.strip().split()[0]
                            is_paired = "paired" in rest
                            is_reachable = dev_id in available_ids or "reachable" in rest
                            devices.append({
                                "id": dev_id,
                                "name": name,
                                "is_paired": is_paired,
                                "is_reachable": is_reachable,
                            })

            self._cached_devices = devices
            return devices
        except Exception as e:
            logger.warning("Failed to list KDE Connect devices: %s", e)
            return self._cached_devices

    async def get_active_device(self) -> Optional[Dict[str, Any]]:
        """
        Returns the primary paired and reachable Android device.
        If a specific target_device_id is configured, checks that first.
        """
        devices = await self.list_devices()
        if not devices:
            return None

        if self.target_device_id:
            for d in devices:
                if d["id"] == self.target_device_id:
                    return d

        # Prefer reachable paired device
        for d in devices:
            if d.get("is_paired") and d.get("is_reachable"):
                return d

        # Fallback to any paired device
        for d in devices:
            if d.get("is_paired"):
                return d

        return devices[0] if devices else None

    async def ring_phone(self, device_id: Optional[str] = None) -> Dict[str, Any]:
        """Triggers the 'Find My Phone' ring sound on the phone."""
        dev = await self.get_active_device()
        target_id = device_id or (dev["id"] if dev else None)
        if not target_id:
            return {"status": "error", "message": "No paired Android phone detected."}

        cli = shutil.which("kdeconnect-cli")
        if not cli:
            return {"status": "error", "message": "kdeconnect-cli not found."}

        loop = asyncio.get_running_loop()
        try:
            res = await loop.run_in_executor(
                None,
                lambda: subprocess.run(
                    [cli, "-d", target_id, "--ring"],
                    capture_output=True,
                    text=True,
                    timeout=5.0,
                    check=False,
                ),
            )
            if res.returncode == 0:
                dev_name = dev.get("name", "Phone") if dev else "Phone"
                return {
                    "status": "success",
                    "message": f"Ringing {dev_name} to help you locate it.",
                    "device_id": target_id,
                }
            return {
                "status": "error",
                "message": res.stderr.strip() or f"Failed with exit code {res.returncode}",
            }
        except Exception as e:
            return {"status": "error", "message": str(e)}

    async def ping_phone(self, message: str = "Astra Test Ping", device_id: Optional[str] = None) -> Dict[str, Any]:
        """Sends a notification ping to the Android device."""
        dev = await self.get_active_device()
        target_id = device_id or (dev["id"] if dev else None)
        if not target_id:
            return {"status": "error", "message": "No paired Android phone detected."}

        cli = shutil.which("kdeconnect-cli")
        if not cli:
            return {"status": "error", "message": "kdeconnect-cli not found."}

        loop = asyncio.get_running_loop()
        try:
            res = await loop.run_in_executor(
                None,
                lambda: subprocess.run(
                    [cli, "-d", target_id, "--ping-msg", message],
                    capture_output=True,
                    text=True,
                    timeout=5.0,
                    check=False,
                ),
            )
            return {
                "status": "success" if res.returncode == 0 else "error",
                "message": f"Ping sent: '{message}'" if res.returncode == 0 else res.stderr.strip(),
            }
        except Exception as e:
            return {"status": "error", "message": str(e)}

    async def get_battery_status(self, device_id: Optional[str] = None) -> Dict[str, Any]:
        """
        Attempts to read battery percentage and charging status from D-Bus.
        """
        dev = await self.get_active_device()
        target_id = device_id or (dev["id"] if dev else None)
        if not target_id:
            return {"status": "error", "message": "No paired Android phone detected."}

        try:
            from dbus_fast.aio import MessageBus
            from dbus_fast import BusType

            bus = await MessageBus(bus_type=BusType.SESSION).connect()
            introspection = await bus.introspect(
                "org.kde.kdeconnect",
                f"/modules/kdeconnect/devices/{target_id}/battery",
            )
            proxy = bus.get_proxy_object(
                "org.kde.kdeconnect",
                f"/modules/kdeconnect/devices/{target_id}/battery",
                introspection,
            )
            battery_iface = proxy.get_interface("org.kde.kdeconnect.device.battery")
            charge = await battery_iface.get_charge()  # type: ignore
            is_charging = await battery_iface.get_is_charging()  # type: ignore
            bus.disconnect()

            return {
                "status": "success",
                "device_id": target_id,
                "charge_percent": int(charge),
                "is_charging": bool(is_charging),
            }
        except Exception as e:
            logger.debug("D-Bus battery query failed: %s", e)
            return {
                "status": "unknown",
                "device_id": target_id,
                "message": "Battery status currently unavailable from phone plugin.",
            }

    async def get_device_ip(self, device_id: Optional[str] = None) -> Optional[str]:
        """
        Retrieves the reachable IP address of the Android device.
        Checks KDE Connect D-Bus reachableAddresses, falling back to default network gateway (hotspot).
        """
        dev = await self.get_active_device()
        target_id = device_id or (dev["id"] if dev else None)
        if not target_id:
            return None

        # 1. Try KDE Connect D-Bus reachableAddresses
        try:
            from dbus_fast.aio import MessageBus
            from dbus_fast import BusType

            bus = await MessageBus(bus_type=BusType.SESSION).connect()
            obj_path = f"/modules/kdeconnect/devices/{target_id}"
            introspection = await bus.introspect("org.kde.kdeconnect", obj_path)
            proxy = bus.get_proxy_object("org.kde.kdeconnect", obj_path, introspection)
            props = proxy.get_interface("org.freedesktop.DBus.Properties")
            addrs = await props.call_get("org.kde.kdeconnect.device", "reachableAddresses")  # type: ignore
            bus.disconnect()

            val = getattr(addrs, "value", addrs)
            if isinstance(val, (list, tuple)) and val:
                for ip in val:
                    ip_str = str(ip).strip()
                    if ip_str and not ip_str.startswith("127."):
                        return ip_str
        except Exception as e:
            logger.debug("D-Bus reachableAddresses lookup failed: %s", e)

        # 2. Parse the address KDE Connect itself reports ("... on 192.168.1.14 via LAN")
        cli = shutil.which("kdeconnect-cli")
        if cli:
            try:
                res = await loop.run_in_executor(
                    None,
                    lambda: subprocess.run(
                        [cli, "-l"],
                        capture_output=True,
                        text=True,
                        timeout=5.0,
                        check=False,
                    ),
                )
                if res.returncode == 0:
                    for line in res.stdout.splitlines():
                        if target_id not in line:
                            continue
                        match = re.search(r"\bon\s+([0-9a-fA-F:.]+)\s+via\b", line)
                        if match:
                            return match.group(1).strip()
            except Exception as e:
                logger.debug("kdeconnect-cli address lookup failed: %s", e)

        # 3. Fallback: Check default network gateway (e.g. phone hotspot gateway 192.168.43.1 / 10.x.x.x)
        loop = asyncio.get_running_loop()
        try:
            res = await loop.run_in_executor(
                None,
                lambda: subprocess.run(
                    ["ip", "route", "show", "default"],
                    capture_output=True,
                    text=True,
                    timeout=2.0,
                    check=False,
                ),
            )
            if res.returncode == 0:
                parts = res.stdout.split()
                if "via" in parts:
                    idx = parts.index("via")
                    if idx + 1 < len(parts):
                        return parts[idx + 1]
        except Exception:
            pass

        return None
