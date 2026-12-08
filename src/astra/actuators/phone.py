"""
Phone Actuator for Astra 2.0.

Dispatches validated phone_control tool actions to PhoneIntegrationService.
Governed strictly by SecurityGateway (Tier 0 for inspection, Tier 2 for sending SMS / calling).
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from astra.actuators.base import BaseActuator
from astra.integrations.phone.service import PhoneIntegrationService

logger = logging.getLogger("astra.actuators.phone")


class PhoneActuator(BaseActuator):
    """
    Actuator executing Android phone operations (KDE Connect).
    """

    name: str = "phone_actuator"

    def __init__(self, service: Optional[PhoneIntegrationService] = None) -> None:
        self.service = service or PhoneIntegrationService()

    async def execute(self, tool_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Executes a cleared phone_control action.
        """
        action = arguments.get("action", "get_status")
        recipient = arguments.get("recipient") or ""
        message = arguments.get("message") or ""
        limit = arguments.get("limit") or 5

        logger.info("Executing Phone action '%s' with recipient='%s'", action, recipient)

        try:
            if action == "get_status":
                return await self.service.get_status()

            elif action == "ring_phone":
                return await self.service.ring_phone()

            elif action == "mute_ringing":
                return await self.service.mute_ringing()

            elif action in ("list_messages", "read_conversation"):
                return await self.service.list_messages(limit=int(limit))

            elif action == "send_sms":
                if not recipient or not message:
                    return {
                        "status": "error",
                        "message": "Both 'recipient' and 'message' are required to send an SMS.",
                    }
                return await self.service.send_sms(recipient=recipient, message=message)

            elif action == "find_contact":
                if not recipient:
                    return {
                        "status": "error",
                        "message": "Recipient name or number is required to search contacts.",
                    }
                return await self.service.find_contact(query=recipient)

            elif action == "initiate_call":
                if not recipient:
                    return {
                        "status": "error",
                        "message": "Recipient name or phone number is required to make a call.",
                    }
                return await self.service.initiate_call(recipient=recipient)

            return {
                "status": "error",
                "message": f"Unknown phone action: '{action}'",
            }
        except Exception as e:
            logger.error("Phone actuator error on action '%s': %s", action, e)
            return {"status": "error", "message": str(e)}
