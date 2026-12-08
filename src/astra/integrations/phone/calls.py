"""
Telephony and Call Manager for Astra 2.0 Phone Integration.

Monitors incoming and missed calls via KDE Connect D-Bus (org.kde.kdeconnect.device.telephony),
emits real-time call events to Astra's EventBus, and handles call action dispatching.
"""

from __future__ import annotations

import asyncio
import logging
import re
import shutil
import subprocess
from typing import Any, Callable, Dict, Optional

from astra.events.bus import AsyncEventBus
from astra.events.events import IncomingCallReceived, MissedCallReceived
from astra.integrations.phone.contacts import ContactsManager, normalize_number
from astra.integrations.phone.termux import TermuxClient

logger = logging.getLogger("astra.integrations.phone.calls")


class CallManager:
    """
    Coordinates phone call awareness, ring muting, and call initiation triggers.
    Adheres strictly to actual Android and KDE Connect security boundaries:
    - Incoming / missed call detection: Supported via KDE Connect Telephony plugin.
    - Muting phone ring: Supported via sendMutePacket.
    - Initiating calls: Hands-free automatic dialing via Termux:API, with KDE Connect tel: fallback.
    - Answering / hanging up: Restricted by Android Telecom framework.
    """

    def __init__(
        self,
        event_bus: Optional[AsyncEventBus] = None,
        contacts: Optional[ContactsManager] = None,
        termux: Optional[TermuxClient] = None,
        kde_client: Optional[Any] = None,
    ) -> None:
        self.bus = event_bus
        self.contacts = contacts or ContactsManager()
        self.termux = termux or TermuxClient()
        self.kde_client = kde_client
        self._listener_task: Optional[asyncio.Task[None]] = None
        self._is_listening: bool = False

    async def start_listening(self, device_id: str) -> None:
        """Starts background D-Bus signal subscription for telephony events."""
        if self._is_listening:
            return
        self._is_listening = True
        self._listener_task = asyncio.create_task(
            self._dbus_telephony_loop(device_id),
            name="astra-phone-call-listener",
        )

    async def stop_listening(self) -> None:
        """Stops telephony background listener."""
        self._is_listening = False
        if self._listener_task and not self._listener_task.done():
            self._listener_task.cancel()
            try:
                await self._listener_task
            except asyncio.CancelledError:
                pass
        self._listener_task = None

    async def _dbus_telephony_loop(self, device_id: str) -> None:
        """
        Subscribes to telephony signals from KDE Connect on the session bus.
        """
        try:
            from dbus_fast.aio import MessageBus
            from dbus_fast import BusType

            bus = await MessageBus(bus_type=BusType.SESSION).connect()
            obj_path = f"/modules/kdeconnect/devices/{device_id}/telephony"

            try:
                introspection = await bus.introspect("org.kde.kdeconnect", obj_path)
                proxy = bus.get_proxy_object("org.kde.kdeconnect", obj_path, introspection)
                iface = proxy.get_interface("org.kde.kdeconnect.device.telephony")

                def _on_call_received(event_type: str, number: str, contact_name: str) -> None:
                    asyncio.create_task(
                        self.handle_call_signal(event_type, number, contact_name)
                    )

                if hasattr(iface, "on_call_received"):
                    iface.on_call_received(_on_call_received)  # type: ignore

                while self._is_listening:
                    await asyncio.sleep(2.0)
            finally:
                bus.disconnect()

        except asyncio.CancelledError:
            pass
        except Exception as e:
            logger.debug("Telephony D-Bus loop error: %s", e)

    async def handle_call_signal(
        self,
        event_type: str,
        phone_number: str,
        caller_name: str = "",
    ) -> None:
        """
        Processes an incoming or missed call notification from the device.
        """
        norm_number = normalize_number(phone_number)
        display_name = caller_name.strip() or self.contacts.resolve_caller_name(norm_number)

        evt_lower = event_type.lower()
        if "missed" in evt_lower:
            logger.info("Missed call detected from: %s (%s)", display_name, norm_number)
            if self.bus:
                await self.bus.publish(
                    MissedCallReceived(
                        caller_name=display_name,
                        phone_number=norm_number,
                    )
                )
        else:
            logger.info("Incoming call detected from: %s (%s)", display_name, norm_number)
            if self.bus:
                await self.bus.publish(
                    IncomingCallReceived(
                        caller_name=display_name,
                        phone_number=norm_number,
                    )
                )

    async def mute_ringing(self, device_id: str) -> Dict[str, Any]:
        """Sends a request to mute the phone's ringer via KDE Connect."""
        if not device_id:
            return {"status": "error", "message": "No active device specified."}

        try:
            from dbus_fast.aio import MessageBus
            from dbus_fast import BusType

            bus = await MessageBus(bus_type=BusType.SESSION).connect()
            obj_path = f"/modules/kdeconnect/devices/{device_id}/telephony"
            introspection = await bus.introspect("org.kde.kdeconnect", obj_path)
            proxy = bus.get_proxy_object("org.kde.kdeconnect", obj_path, introspection)
            iface = proxy.get_interface("org.kde.kdeconnect.device.telephony")

            if hasattr(iface, "call_send_mute_packet"):
                await iface.call_send_mute_packet()  # type: ignore

            bus.disconnect()
            return {"status": "success", "message": "Ringer mute signal sent to phone."}
        except Exception as e:
            logger.debug("Mute ringer via D-Bus failed: %s", e)
            return {"status": "error", "message": f"Could not mute ringer: {e}"}

    async def initiate_call(
        self,
        device_id: str,
        target: str,
    ) -> Dict[str, Any]:
        """
        Initiates a phone call to the target contact or number.
        1. Attempts 100% hands-free automatic SIM dialing via Termux:API (if connected).
        2. Falls back to KDE Connect tel:<number> dialer intent (opens dialer on phone).
        """
        norm_number = self.contacts.resolve_phone_number(target) or normalize_number(target)
        if not norm_number or len(norm_number) < 3:
            return {"status": "error", "message": f"Could not resolve phone number for '{target}'."}

        contact_name = self.contacts.resolve_caller_name(norm_number)

        # 1. Attempt 100% hands-free direct dialing via Termux
        target_ip = None
        if self.kde_client and hasattr(self.kde_client, "get_device_ip"):
            try:
                target_ip = await self.kde_client.get_device_ip(device_id)
            except Exception as ip_err:
                logger.debug("Failed resolving target IP for Termux: %s", ip_err)

        if self.termux and not target_ip:
            self.termux.last_error = "No phone IP address is known from KDE Connect."

        if self.termux and target_ip:
            is_termux_live = await self.termux.probe_connection(target_ip)
            if is_termux_live:
                termux_res = await self.termux.initiate_call(target_ip, norm_number)
                if termux_res.get("status") == "success":
                    termux_res["recipient"] = contact_name
                    termux_res["phone_number"] = norm_number
                    termux_res["message"] = f"Calling {contact_name} ({norm_number}) hands-free through your phone SIM card."
                    return termux_res
                logger.warning("Termux call failed (%s); falling back to KDE Connect dialer", termux_res.get("message"))

        # 2. Fallback: KDE Connect URL share with tel: URI (opens Android dialer with number)
        cli = shutil.which("kdeconnect-cli")
        if cli and device_id:
            tel_uri = f"tel:{norm_number}"
            loop = asyncio.get_running_loop()
            try:
                res = await loop.run_in_executor(
                    None,
                    lambda: subprocess.run(
                        [cli, "-d", device_id, "--share", tel_uri],
                        capture_output=True,
                        text=True,
                        timeout=5.0,
                        check=False,
                    ),
                )
                if res.returncode == 0:
                    reason = (getattr(self.termux, "last_error", "") or "Termux bridge unavailable").strip()
                    message = (
                        f"Opened the phone dialer for {contact_name} ({norm_number}), "
                        "but the call was NOT placed."
                    )
                    if reason:
                        message += f" Hands-free dialing is unavailable: {reason}"
                    return {
                        "status": "partial",
                        "method": "kdeconnect_dialer",
                        "placed_call": False,
                        "recipient": contact_name,
                        "phone_number": norm_number,
                        "reason": reason,
                        "message": message,
                    }
            except Exception as e:
                logger.debug("tel: URI share failed: %s", e)

        reason = (getattr(self.termux, "last_error", "") or "Termux bridge unavailable").strip()
        message = f"The call to {contact_name} ({norm_number}) was NOT placed."
        if reason:
            message += f" Reason: {reason}"
        return {
            "status": "partial",
            "placed_call": False,
            "recipient": contact_name,
            "phone_number": norm_number,
            "reason": reason,
            "message": message,
        }

    async def answer_call(self) -> Dict[str, Any]:
        """Explains why call answering is not supported without companion dialer service."""
        return {
            "status": "unsupported",
            "message": "Answering phone calls remotely is restricted by Android OS permissions (requires default dialer or Telecom InCallService).",
        }

    async def hangup_call(self) -> Dict[str, Any]:
        """Explains why call termination is not supported without companion dialer service."""
        return {
            "status": "unsupported",
            "message": "Terminating phone calls remotely is restricted by Android OS permissions (requires default dialer or Telecom InCallService).",
        }
