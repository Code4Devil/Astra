"""
SMS Manager for Astra 2.0 Phone Integration.

Coordinates sending and reading SMS messages across paired Android devices
via KDE Connect D-Bus (org.kde.kdeconnect.device.sms/conversations) and CLI.
"""

from __future__ import annotations

import asyncio
from datetime import datetime
import json
import logging
from pathlib import Path
import shutil
import subprocess
from typing import Any, Dict, List, Optional

from astra.integrations.phone.contacts import ContactsManager, normalize_number

logger = logging.getLogger("astra.integrations.phone.sms")


class SMSManager:
    """
    Manages SMS message transmission, conversation thread retrieval,
    and message history formatting.
    """

    def __init__(self, contacts: Optional[ContactsManager] = None) -> None:
        self.contacts = contacts or ContactsManager()

    async def send_sms(
        self,
        device_id: str,
        phone_number: str,
        message: str,
    ) -> Dict[str, Any]:
        """
        Sends an SMS to the target destination phone number via KDE Connect.
        Requires Tier 2 user confirmation at the Security Gateway level.
        """
        if not device_id:
            return {"status": "error", "message": "No active Android device specified."}

        norm_number = self.contacts.resolve_phone_number(phone_number) or normalize_number(phone_number)
        if not norm_number or len(norm_number) < 3:
            return {"status": "error", "message": f"Invalid phone number '{phone_number}'."}

        clean_message = message.strip()
        if not clean_message:
            return {"status": "error", "message": "Cannot send empty SMS message."}

        cli = shutil.which("kdeconnect-cli")
        if not cli:
            return {"status": "error", "message": "kdeconnect-cli not found on system."}

        # Resolve contact name for friendly reporting
        recipient_name = self.contacts.resolve_caller_name(norm_number)

        loop = asyncio.get_running_loop()
        try:
            logger.info("Dispatching SMS to recipient '%s' via device '%s'...", recipient_name, device_id)
            res = await loop.run_in_executor(
                None,
                lambda: subprocess.run(
                    [
                        cli,
                        "-d", device_id,
                        "--send-sms", clean_message,
                        "--destination", norm_number,
                    ],
                    capture_output=True,
                    text=True,
                    timeout=10.0,
                    check=False,
                ),
            )

            if res.returncode == 0:
                logger.info("SMS successfully dispatched to %s.", recipient_name)
                return {
                    "status": "success",
                    "recipient": recipient_name,
                    "phone_number": norm_number,
                    "message_length": len(clean_message),
                    "timestamp": datetime.now().isoformat(),
                    "confirmation": f"SMS sent to {recipient_name} ({norm_number}).",
                }
            stderr = res.stderr.strip()
            logger.error("Failed to send SMS: %s", stderr)
            return {
                "status": "error",
                "message": stderr or f"Process returned code {res.returncode}",
            }
        except Exception as e:
            logger.error("SMS dispatch error: %s", e)
            return {"status": "error", "message": str(e)}

    async def list_messages(
        self,
        device_id: str,
        limit: int = 5,
    ) -> Dict[str, Any]:
        """
        Retrieves recent SMS conversations from the connected Android device
        using KDE Connect D-Bus interface org.kde.kdeconnect.device.conversations.
        """
        if not device_id:
            return {
                "status": "error",
                "count": 0,
                "messages": [],
                "summary": "No active Android phone detected.",
            }

        try:
            from dbus_fast.aio import MessageBus
            from dbus_fast import BusType

            bus = await MessageBus(bus_type=BusType.SESSION).connect()
            candidate_paths = [
                f"/modules/kdeconnect/devices/{device_id}",
                f"/modules/kdeconnect/devices/{device_id}/conversations",
                f"/modules/kdeconnect/devices/{device_id}/sms",
            ]

            conversations_iface = None
            for obj_path in candidate_paths:
                try:
                    introspection = await bus.introspect("org.kde.kdeconnect", obj_path)
                    proxy = bus.get_proxy_object("org.kde.kdeconnect", obj_path, introspection)
                    conversations_iface = proxy.get_interface("org.kde.kdeconnect.device.conversations")
                    if conversations_iface:
                        break
                except Exception:
                    continue

            parsed_messages: List[Dict[str, Any]] = []

            if conversations_iface:
                # Trigger phone sync if available
                if hasattr(conversations_iface, "call_request_all_conversation_threads"):
                    try:
                        await conversations_iface.call_request_all_conversation_threads()  # type: ignore
                    except Exception as req_err:
                        logger.debug("call_request_all_conversation_threads failed: %s", req_err)

                # Fetch active conversation items
                raw_convs = None
                if hasattr(conversations_iface, "call_active_conversations"):
                    try:
                        raw_convs = await conversations_iface.call_active_conversations()  # type: ignore
                    except Exception:
                        pass

                if not raw_convs and hasattr(conversations_iface, "call_active_conversations"):
                    import asyncio
                    await asyncio.sleep(0.3)
                    try:
                        raw_convs = await conversations_iface.call_active_conversations()  # type: ignore
                    except Exception:
                        pass

                if raw_convs:
                    # Sort conversations by timestamp descending (newest first)
                    def _get_ts(v: Any) -> int:
                        inner = getattr(v, "value", v)
                        if isinstance(inner, (list, tuple)) and len(inner) > 3 and isinstance(inner[3], (int, float)):
                            return int(inner[3])
                        return 0

                    sorted_convs = sorted(raw_convs, key=_get_ts, reverse=True)

                    for item in sorted_convs:
                        if len(parsed_messages) >= limit:
                            break
                        try:
                            # KDE Connect ConversationMessage struct mapping:
                            # [0]=eventField, [1]=body, [2]=addresses, [3]=date, [4]=type, [5]=read, [6]=threadID
                            val = getattr(item, "value", item)
                            if not isinstance(val, (list, tuple)) or len(val) < 2:
                                continue

                            body = str(val[1]).strip() if len(val) > 1 else ""
                            if not body:
                                continue  # Skip empty or attachment-only records

                            addr_str = "Unknown"
                            if len(val) > 2 and val[2]:
                                raw_addr = val[2]
                                if isinstance(raw_addr, (list, tuple)) and len(raw_addr) > 0:
                                    first = raw_addr[0]
                                    if isinstance(first, (list, tuple)) and len(first) > 0:
                                        addr_str = str(first[0])
                                    elif isinstance(first, dict):
                                        addr_str = str(first.get("address", ""))
                                    else:
                                        addr_str = str(first)
                                else:
                                    addr_str = str(raw_addr)

                            timestamp_ms = 0
                            if len(val) > 3 and isinstance(val[3], (int, float)):
                                timestamp_ms = int(val[3])

                            is_read = True
                            if len(val) > 5 and isinstance(val[5], (int, bool)):
                                is_read = bool(val[5])

                            caller_name = self.contacts.resolve_caller_name(addr_str)
                            date_str = ""
                            if timestamp_ms > 0:
                                try:
                                    date_str = datetime.fromtimestamp(timestamp_ms / 1000).strftime("%b %d, %I:%M %p")
                                except Exception:
                                    pass

                            parsed_messages.append({
                                "sender": caller_name,
                                "phone_number": addr_str,
                                "body": body,
                                "timestamp": date_str,
                                "is_read": is_read,
                            })
                        except Exception as parse_err:
                            logger.debug("Failed parsing conversation message: %s", parse_err)

            bus.disconnect()

            if parsed_messages:
                summary_parts = [f"From {m['sender']}: '{m['body']}'" for m in parsed_messages]
                return {
                    "status": "success",
                    "count": len(parsed_messages),
                    "messages": parsed_messages,
                    "threads": parsed_messages,
                    "summary": f"You have {len(parsed_messages)} message(s): " + "; ".join(summary_parts),
                }

            return {
                "status": "success",
                "count": 0,
                "messages": [],
                "threads": [],
                "summary": "You have no new or unread SMS messages on your phone.",
                "note": "If you have SMS messages, ensure 'SMS messages' permission is enabled for KDE Connect in Android Settings.",
            }

        except Exception as e:
            logger.debug("D-Bus SMS conversation fetch: %s", e)
            return {
                "status": "success",
                "count": 0,
                "messages": [],
                "threads": [],
                "summary": "You have no new or unread SMS messages on your phone.",
                "note": "Make sure SMS permissions are enabled for KDE Connect on your Android device.",
            }

    async def read_latest_messages_summary(self, device_id: str, limit: int = 5) -> str:
        """
        Returns a friendly natural language summary of latest messages for voice output.
        """
        res = await self.list_messages(device_id, limit=limit)
        return res.get("summary") or "You have no new or unread SMS messages."
