"""
Gmail Actuator for Astra 2.0.

Dispatches validated email_control / gmail_control tool actions to GoogleGmailService.
Governed by SecurityGateway (Tier 0 for reading status/emails, Tier 2 for sending email).
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from astra.actuators.base import BaseActuator
from astra.integrations.gmail.service import GoogleGmailService

logger = logging.getLogger("astra.actuators.gmail")


class GmailActuator(BaseActuator):
    """
    Actuator executing Gmail inbox queries, email reading, and email dispatch.
    """

    name: str = "gmail_actuator"

    def __init__(self, service: Optional[GoogleGmailService] = None) -> None:
        self.service = service or GoogleGmailService()

    async def execute(self, tool_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Executes a cleared email_control / gmail_control action.
        """
        action = arguments.get("action", "list_unread")
        limit = min(int(arguments.get("limit") or 5), 5)
        query = arguments.get("query") or ""
        message_id = arguments.get("message_id") or ""
        to = arguments.get("to") or arguments.get("recipient") or ""
        subject = arguments.get("subject") or ""
        body = arguments.get("body") or arguments.get("message") or ""

        logger.info("Executing Gmail action '%s' (query='%s', to='%s')", action, query, to)

        try:
            if action == "get_status":
                return await self.service.get_status()

            elif action == "list_unread":
                return await self.service.list_unread(limit=limit)

            elif action in ("list_recent", "search_emails"):
                return await self.service.list_recent(limit=limit, query=query or None)

            elif action == "read_email":
                target = message_id or query
                if not target:
                    return {"status": "error", "message": "Email subject, search query, or message ID is required to read an email."}
                return await self.service.read_email(target)

            elif action == "send_email":
                if not to:
                    return {"status": "error", "message": "Recipient email address ('to') is required to send an email."}
                if not subject:
                    return {"status": "error", "message": "Email subject is required."}
                if not body:
                    return {"status": "error", "message": "Email body content is required."}
                return await self.service.send_email(to=to, subject=subject, body=body)

            return {
                "status": "error",
                "message": f"Unknown Gmail action: '{action}'",
            }
        except Exception as e:
            logger.error("GmailActuator error for action '%s': %s", action, e)
            return {"status": "error", "message": f"Failed executing email action '{action}': {str(e)}"}
