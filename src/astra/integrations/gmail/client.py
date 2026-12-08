"""
Google Gmail API v1 Client for Astra 2.0.

Provides non-blocking asynchronous methods for listing unread/recent emails,
reading message contents, searching threads, and sending emails via google-api-python-client.
"""

from __future__ import annotations

import asyncio
import base64
from email.mime.text import MIMEText
import logging
from typing import Any, Dict, List, Optional

from astra.integrations.gmail.auth import GoogleGmailAuth

logger = logging.getLogger("astra.integrations.gmail.client")


class GoogleGmailClient:
    """
    Asynchronous client wrapper around Google Gmail API v1.
    """

    def __init__(self, auth: Optional[GoogleGmailAuth] = None) -> None:
        self.auth = auth or GoogleGmailAuth()
        self._service: Optional[Any] = None

    def _get_sync_service(self) -> Any:
        """Builds or returns cached Google Gmail API v1 service resource."""
        creds = self.auth.get_credentials()
        if not creds:
            raise RuntimeError(
                "Gmail is not authorized. Please link your Google account for Gmail."
            )

        if self._service is None:
            from googleapiclient.discovery import build
            self._service = build("gmail", "v1", credentials=creds, cache_discovery=False)
        return self._service

    async def get_profile(self) -> Dict[str, Any]:
        """Returns the user profile (email address, total messages)."""
        loop = asyncio.get_running_loop()

        def _sync_profile() -> Dict[str, Any]:
            svc = self._get_sync_service()
            return svc.users().getProfile(userId="me").execute()

        try:
            return await loop.run_in_executor(None, _sync_profile)
        except Exception as e:
            logger.error("Error fetching Gmail profile: %s", e)
            raise

    async def list_messages(
        self,
        query: str = "is:unread",
        max_results: int = 10,
    ) -> List[Dict[str, Any]]:
        """
        Lists message summaries matching a search query (e.g. 'is:unread', 'from:boss', etc.).
        """
        loop = asyncio.get_running_loop()

        def _sync_list() -> List[Dict[str, Any]]:
            svc = self._get_sync_service()
            res = svc.users().messages().list(userId="me", q=query, maxResults=max_results).execute()
            messages = res.get("messages", [])
            results = []
            for m in messages:
                msg_data = self._sync_get_message(svc, m["id"], format="metadata")
                if msg_data:
                    results.append(msg_data)
            return results

        try:
            return await loop.run_in_executor(None, _sync_list)
        except Exception as e:
            logger.error("Error listing Gmail messages: %s", e)
            raise

    def _sync_get_message(self, svc: Any, msg_id: str, format: str = "full") -> Optional[Dict[str, Any]]:
        """Internal helper to fetch and parse a single message."""
        try:
            raw = svc.users().messages().get(userId="me", id=msg_id, format=format).execute()
            payload = raw.get("payload", {})
            headers = {h["name"].lower(): h["value"] for h in payload.get("headers", [])}

            # Parse sender, subject, date
            sender = headers.get("from", "Unknown")
            subject = headers.get("subject", "(No Subject)")
            date = headers.get("date", "")
            snippet = raw.get("snippet", "")[:120]

            if format == "metadata":
                return {
                    "id": raw["id"],
                    "sender": sender,
                    "subject": subject,
                    "date": date,
                    "snippet": snippet,
                }

            # Parse body text if full format requested
            body_text = snippet
            parts = payload.get("parts", [])
            if parts:
                for part in parts:
                    if part.get("mimeType") == "text/plain":
                        data = part.get("body", {}).get("data")
                        if data:
                            try:
                                body_text = base64.urlsafe_b64decode(data.encode("ASCII")).decode("utf-8")
                                break
                            except Exception:
                                pass
            elif payload.get("body", {}).get("data"):
                try:
                    body_text = base64.urlsafe_b64decode(payload["body"]["data"].encode("ASCII")).decode("utf-8")
                except Exception:
                    pass

            return {
                "id": raw["id"],
                "thread_id": raw.get("threadId"),
                "sender": sender,
                "subject": subject,
                "date": date,
                "snippet": snippet,
                "body": body_text[:800],  # Lean limit for LLM prompt safety
                "label_ids": raw.get("labelIds", []),
            }
        except Exception as e:
            logger.debug("Failed parsing message %s: %s", msg_id, e)
            return None

    async def get_message(self, message_id: str) -> Optional[Dict[str, Any]]:
        """Retrieves full email details by message ID."""
        loop = asyncio.get_running_loop()

        def _sync_get() -> Optional[Dict[str, Any]]:
            svc = self._get_sync_service()
            return self._sync_get_message(svc, message_id, format="full")

        try:
            return await loop.run_in_executor(None, _sync_get)
        except Exception as e:
            logger.error("Error retrieving Gmail message %s: %s", message_id, e)
            raise

    async def send_message(
        self,
        to: str,
        subject: str,
        body: str,
    ) -> Dict[str, Any]:
        """
        Sends an email message via Gmail.
        """
        loop = asyncio.get_running_loop()

        def _sync_send() -> Dict[str, Any]:
            svc = self._get_sync_service()
            message = MIMEText(body)
            message["to"] = to
            message["subject"] = subject
            raw_encoded = base64.urlsafe_b64encode(message.as_bytes()).decode("utf-8")
            return svc.users().messages().send(userId="me", body={"raw": raw_encoded}).execute()

        try:
            res = await loop.run_in_executor(None, _sync_send)
            return {
                "status": "success",
                "message_id": res.get("id"),
                "to": to,
                "subject": subject,
            }
        except Exception as e:
            logger.error("Error sending email to %s: %s", to, e)
            raise

    async def mark_as_read(self, message_id: str) -> bool:
        """Removes the UNREAD label from a message."""
        loop = asyncio.get_running_loop()

        def _sync_mark() -> bool:
            svc = self._get_sync_service()
            svc.users().messages().modify(
                userId="me",
                id=message_id,
                body={"removeLabelIds": ["UNREAD"]},
            ).execute()
            return True

        try:
            return await loop.run_in_executor(None, _sync_mark)
        except Exception as e:
            logger.debug("Failed marking message %s as read: %s", message_id, e)
            return False
