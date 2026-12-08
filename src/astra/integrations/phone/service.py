"""
Unified Phone Integration Service for Astra 2.0.

Integrates Android phone capabilities through KDE Connect:
- Device discovery and reachability
- Battery status
- SMS reading and sending
- Contact resolution
- Call awareness and dialer triggering
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, List, Optional

from astra.config.settings import AstraSettings, get_settings
from astra.events.bus import AsyncEventBus
from astra.events.events import PhoneDeviceStatusChanged
from astra.integrations.base import BaseIntegration
from astra.integrations.phone.calls import CallManager
from astra.integrations.phone.client import KDEConnectClient
from astra.integrations.phone.contacts import ContactsManager
from astra.integrations.phone.sms import SMSManager
from astra.integrations.phone.termux import TermuxClient

logger = logging.getLogger("astra.integrations.phone.service")


class PhoneIntegrationService(BaseIntegration):
    """
    Main integration service connecting Astra to the user's Android phone.
    """

    name: str = "phone"

    def __init__(
        self,
        event_bus: Optional[AsyncEventBus] = None,
        settings: Optional[AstraSettings] = None,
    ) -> None:
        super().__init__()
        self.bus = event_bus
        self.settings = settings or get_settings()

        target_dev = self.settings.phone.device_id if hasattr(self.settings, "phone") else None
        self.client = KDEConnectClient(target_device_id=target_dev)
        self.contacts = ContactsManager()
        self.sms = SMSManager(contacts=self.contacts)
        self.termux = TermuxClient()
        self.calls = CallManager(
            event_bus=self.bus,
            contacts=self.contacts,
            termux=self.termux,
            kde_client=self.client,
        )
        self._active_device: Optional[Dict[str, Any]] = None
        self._poll_task: Optional[asyncio.Task[None]] = None

    @property
    def active_device_id(self) -> Optional[str]:
        return self._active_device.get("id") if self._active_device else None

    @property
    def active_device_name(self) -> str:
        return self._active_device.get("name", "Android Phone") if self._active_device else "Android Phone"

    async def initialize(self) -> bool:
        """Initializes device discovery and starts call listener."""
        try:
            self._is_initialized = True
            dev = await self.client.get_active_device()
            self._active_device = dev
            self._is_connected = bool(dev and dev.get("is_reachable"))

            if dev:
                logger.info(
                    "Phone integration connected to device '%s' (id=%s, reachable=%s)",
                    dev.get("name"),
                    dev.get("id"),
                    dev.get("is_reachable"),
                )
                if dev.get("is_reachable"):
                    await self.calls.start_listening(dev["id"])
            else:
                logger.info("Phone integration initialized (no active Android device currently reachable).")

            # Start background device watcher
            self._poll_task = asyncio.create_task(
                self._device_poll_loop(), name="astra-phone-device-poll"
            )
            return True
        except Exception as e:
            logger.error("PhoneIntegrationService initialization error: %s", e)
            return False

    async def shutdown(self) -> None:
        """Stops background listeners and polling tasks."""
        if self._poll_task and not self._poll_task.done():
            self._poll_task.cancel()
            try:
                await self._poll_task
            except asyncio.CancelledError:
                pass
        self._poll_task = None

        await self.calls.stop_listening()
        self._is_connected = False
        logger.info("PhoneIntegrationService shut down.")

    async def _device_poll_loop(self) -> None:
        """Periodically polls KDE Connect to detect device arrival or departure."""
        while self.is_initialized:
            try:
                await asyncio.sleep(30.0)
                dev = await self.client.get_active_device()
                was_reachable = self._is_connected
                is_reachable = bool(dev and dev.get("is_reachable"))

                self._active_device = dev
                self._is_connected = is_reachable

                if was_reachable != is_reachable:
                    logger.info("Phone reachability changed: reachable=%s", is_reachable)
                    if self.bus and dev:
                        await self.bus.publish(
                            PhoneDeviceStatusChanged(
                                device_id=dev.get("id", ""),
                                device_name=dev.get("name", ""),
                                is_paired=bool(dev.get("is_paired")),
                                is_reachable=is_reachable,
                            )
                        )
                    if is_reachable and dev:
                        await self.calls.start_listening(dev["id"])
                    elif not is_reachable:
                        await self.calls.stop_listening()

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.debug("Device poll loop error: %s", e)

    async def health_check(self) -> Dict[str, Any]:
        """Provides status diagnostics for the phone connection."""
        daemon_health = await self.client.check_daemon_health()
        dev = self._active_device or await self.client.get_active_device()

        return {
            "integration": self.name,
            "initialized": self.is_initialized,
            "connected": bool(dev and dev.get("is_reachable")),
            "daemon_running": daemon_health.get("running", False),
            "daemon_message": daemon_health.get("message", ""),
            "active_device": {
                "id": dev.get("id") if dev else None,
                "name": dev.get("name") if dev else None,
                "is_paired": dev.get("is_paired") if dev else False,
                "is_reachable": dev.get("is_reachable") if dev else False,
            } if dev else None,
            "total_contacts": len(self.contacts.list_all()),
        }

    # --------------------------------------------------------------------------
    # Public Service Operations
    # --------------------------------------------------------------------------

    async def get_status(self) -> Dict[str, Any]:
        """Returns comprehensive device status including battery if available."""
        dev = await self.client.get_active_device()
        self._active_device = dev
        if not dev:
            daemon_health = await self.client.check_daemon_health()
            msg = "No paired Android phone detected."
            if not daemon_health.get("running"):
                msg += f" Note: {daemon_health.get('message', '')}"
            return {
                "status": "disconnected",
                "connected": False,
                "message": msg,
            }

        battery = await self.client.get_battery_status(dev["id"])
        charge_str = f", Battery: {battery.get('charge_percent')}%" if battery.get("status") == "success" else ""
        state_str = "connected and reachable" if dev.get("is_reachable") else "paired but unreachable"

        return {
            "status": "success",
            "connected": bool(dev.get("is_reachable")),
            "device_id": dev["id"],
            "device_name": dev["name"],
            "is_reachable": dev.get("is_reachable", False),
            "battery": battery,
            "summary": f"{dev['name']} is {state_str}{charge_str}.",
        }

    async def ring_phone(self) -> Dict[str, Any]:
        """Rings the phone to locate it."""
        return await self.client.ring_phone(self.active_device_id)

    async def list_messages(self, limit: int = 5) -> Dict[str, Any]:
        """Reads recent SMS messages."""
        dev_id = self.active_device_id or (await self.client.get_active_device() or {}).get("id")
        if not dev_id:
            return {"status": "error", "message": "No paired phone detected."}
        return await self.sms.list_messages(dev_id, limit=limit)

    async def send_sms(self, recipient: str, message: str) -> Dict[str, Any]:
        """Sends an SMS to a contact or phone number."""
        dev_id = self.active_device_id or (await self.client.get_active_device() or {}).get("id")
        if not dev_id:
            return {"status": "error", "message": "No paired phone detected to send SMS."}
        return await self.sms.send_sms(dev_id, recipient, message)

    async def find_contact(self, query: str) -> Dict[str, Any]:
        """Looks up a contact in the phone contact book."""
        contact = self.contacts.find_contact(query)
        if contact:
            return {
                "status": "success",
                "name": contact.get("name"),
                "phone": contact.get("phone"),
                "all_numbers": contact.get("all_numbers", []),
            }
        return {
            "status": "not_found",
            "message": f"Contact '{query}' not found in contact book.",
        }

    async def initiate_call(self, recipient: str) -> Dict[str, Any]:
        """Initiates a phone call through the phone dialer."""
        dev_id = self.active_device_id or (await self.client.get_active_device() or {}).get("id")
        return await self.calls.initiate_call(dev_id or "", recipient)

    async def mute_ringing(self) -> Dict[str, Any]:
        """Mutes the phone ringer."""
        dev_id = self.active_device_id or (await self.client.get_active_device() or {}).get("id")
        return await self.calls.mute_ringing(dev_id or "")
