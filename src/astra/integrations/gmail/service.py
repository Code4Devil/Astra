"""
High-Level Gmail Integration Service for Astra 2.0.

Provides natural language email operations:
- Checking connection and account status
- Listing unread and recent emails
- Reading message bodies and summaries
- Sending emails (Tier 2 confirmation)
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from astra.integrations.gmail.auth import GoogleGmailAuth
from astra.integrations.gmail.client import GoogleGmailClient

logger = logging.getLogger("astra.integrations.gmail.service")


class GoogleGmailService:
    """
    Main service coordinating Astra's Gmail capabilities.
    """

    def __init__(
        self,
        auth: Optional[GoogleGmailAuth] = None,
        client: Optional[GoogleGmailClient] = None,
    ) -> None:
        self.auth = auth or GoogleGmailAuth()
        self.client = client or GoogleGmailClient(auth=self.auth)
        self._user_email: Optional[str] = None

    async def get_status(self) -> Dict[str, Any]:
        """Checks Gmail integration authorization status and email profile."""
        configured = self.auth.is_configured()
        authenticated = self.auth.is_authenticated()

        if not configured:
            return {
                "status": "offline",
                "configured": False,
                "authenticated": False,
                "summary": "Gmail integration is not configured. Google credentials file not found.",
            }

        if not authenticated:
            return {
                "status": "offline",
                "configured": True,
                "authenticated": False,
                "summary": "Gmail integration requires user authorization.",
            }

        try:
            profile = await self.client.get_profile()
            self._user_email = profile.get("emailAddress", "unknown")
            return {
                "status": "online",
                "configured": True,
                "authenticated": True,
                "email": self._user_email,
                "messages_total": profile.get("messagesTotal", 0),
                "threads_total": profile.get("threadsTotal", 0),
                "summary": f"Gmail connected ({self._user_email}).",
            }
        except Exception as e:
            logger.warning("Could not fetch Gmail profile: %s", e)
            return {
                "status": "error",
                "configured": True,
                "authenticated": True,
                "message": f"Connected, but failed fetching profile: {e}",
                "summary": "Gmail is authorized, but currently unreachable.",
            }

    async def list_unread(self, limit: int = 5) -> Dict[str, Any]:
        """Lists unread emails in the user's inbox."""
        if not self.auth.is_authenticated():
            return {
                "status": "error",
                "count": 0,
                "messages": [],
                "summary": "Gmail is not authorized. Please link your Google account for Gmail.",
            }

        try:
            msgs = await self.client.list_messages(query="is:unread", max_results=limit)
            if not msgs:
                return {
                    "status": "success",
                    "count": 0,
                    "messages": [],
                    "summary": "You have no unread emails, Boss. Your inbox is clean!",
                }

            lines = [f"You have {len(msgs)} unread email(s):"]
            for idx, m in enumerate(msgs, 1):
                lines.append(f"{idx}. From: {m['sender']} | Subject: '{m['subject']}' ({m['date']})")
                if m.get("snippet"):
                    lines.append(f"   Snippet: {m['snippet']}")

            return {
                "status": "success",
                "count": len(msgs),
                "messages": msgs,
                "summary": "\n".join(lines),
            }
        except Exception as e:
            return {"status": "error", "message": f"Failed fetching unread emails: {e}"}

    async def list_recent(self, limit: int = 5, query: Optional[str] = None) -> Dict[str, Any]:
        """Lists recent emails matching an optional search query."""
        if not self.auth.is_authenticated():
            return {
                "status": "error",
                "count": 0,
                "messages": [],
                "summary": "Gmail is not authorized.",
            }

        try:
            q = query.strip() if query else "category:primary"
            msgs = await self.client.list_messages(query=q, max_results=limit)
            if not msgs:
                return {
                    "status": "success",
                    "count": 0,
                    "messages": [],
                    "summary": f"No emails found matching '{q}'.",
                }

            lines = [f"Found {len(msgs)} email(s):"]
            for idx, m in enumerate(msgs, 1):
                lines.append(f"{idx}. From: {m['sender']} | Subject: '{m['subject']}'")
                if m.get("snippet"):
                    lines.append(f"   Preview: {m['snippet']}")

            return {
                "status": "success",
                "count": len(msgs),
                "messages": msgs,
                "summary": "\n".join(lines),
            }
        except Exception as e:
            return {"status": "error", "message": f"Failed fetching recent emails: {e}"}

    async def read_email(self, message_id_or_query: str) -> Dict[str, Any]:
        """Reads full contents of an email by message ID or search query."""
        if not self.auth.is_authenticated():
            return {"status": "error", "message": "Gmail is not authorized."}

        target = message_id_or_query.strip()
        try:
            # If it's a 16-char hex ID
            if len(target) == 16 and not " " in target:
                msg = await self.client.get_message(target)
            else:
                matches = await self.client.list_messages(query=target, max_results=1)
                if not matches:
                    return {"status": "error", "message": f"No email found matching '{target}'."}
                msg = await self.client.get_message(matches[0]["id"])

            if not msg:
                return {"status": "error", "message": "Email could not be retrieved."}

            return {
                "status": "success",
                "message": msg,
                "summary": f"Email from {msg['sender']} on '{msg['subject']}':\n{msg.get('body') or msg.get('snippet')}",
            }
        except Exception as e:
            return {"status": "error", "message": f"Failed reading email: {e}"}

    async def send_email(self, to: str, subject: str, body: str) -> Dict[str, Any]:
        """Dispatches an email via Gmail API."""
        if not self.auth.is_authenticated():
            return {"status": "error", "message": "Gmail is not authorized to send emails."}

        if not to or not subject or not body:
            return {"status": "error", "message": "Recipient ('to'), 'subject', and 'body' are all required."}

        try:
            res = await self.client.send_message(to=to.strip(), subject=subject.strip(), body=body.strip())
            return {
                "status": "success",
                "recipient": to,
                "subject": subject,
                "summary": f"Email sent successfully to {to} with subject '{subject}'.",
            }
        except Exception as e:
            return {"status": "error", "message": f"Failed sending email: {e}"}
