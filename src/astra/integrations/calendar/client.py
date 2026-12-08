"""
Google Calendar API v3 Client for Astra 2.0.

Provides non-blocking asynchronous methods for listing, creating,
updating, and deleting calendar events via google-api-python-client.
"""

from __future__ import annotations

import asyncio
from datetime import datetime
import logging
from typing import Any, Dict, List, Optional

from astra.integrations.calendar.auth import GoogleCalendarAuth

logger = logging.getLogger("astra.integrations.calendar.client")


class GoogleCalendarClient:
    """
    Asynchronous client wrapper around Google Calendar API v3.
    """

    def __init__(self, auth: Optional[GoogleCalendarAuth] = None) -> None:
        self.auth = auth or GoogleCalendarAuth()
        self._service: Optional[Any] = None

    def _get_sync_service(self) -> Any:
        """Builds or returns cached Google Calendar API v3 service resource."""
        creds = self.auth.get_credentials()
        if not creds:
            raise RuntimeError(
                "Google Calendar is not authorized. Please link your Google account."
            )

        if self._service is None:
            from googleapiclient.discovery import build
            self._service = build("calendar", "v3", credentials=creds, cache_discovery=False)
        return self._service

    async def list_events(
        self,
        time_min: Optional[datetime] = None,
        time_max: Optional[datetime] = None,
        max_results: int = 10,
        calendar_id: str = "primary",
    ) -> List[Dict[str, Any]]:
        """
        Retrieves upcoming calendar events within the specified time range.
        """
        loop = asyncio.get_running_loop()

        def _sync_list() -> List[Dict[str, Any]]:
            svc = self._get_sync_service()
            kwargs: Dict[str, Any] = {
                "calendarId": calendar_id,
                "maxResults": max_results,
                "singleEvents": True,
                "orderBy": "startTime",
            }
            if time_min:
                kwargs["timeMin"] = time_min.isoformat()
            if time_max:
                kwargs["timeMax"] = time_max.isoformat()

            events_result = svc.events().list(**kwargs).execute()
            return events_result.get("items", [])

        try:
            return await loop.run_in_executor(None, _sync_list)
        except Exception as e:
            logger.error("Error listing calendar events: %s", e)
            raise

    async def create_event(
        self,
        summary: str,
        start_time: datetime,
        end_time: datetime,
        description: Optional[str] = None,
        location: Optional[str] = None,
        calendar_id: str = "primary",
    ) -> Dict[str, Any]:
        """
        Inserts a new event into the primary calendar.
        """
        loop = asyncio.get_running_loop()

        event_body: Dict[str, Any] = {
            "summary": summary,
            "start": {
                "dateTime": start_time.isoformat(),
            },
            "end": {
                "dateTime": end_time.isoformat(),
            },
        }
        if description:
            event_body["description"] = description
        if location:
            event_body["location"] = location

        def _sync_insert() -> Dict[str, Any]:
            svc = self._get_sync_service()
            return svc.events().insert(calendarId=calendar_id, body=event_body).execute()

        try:
            return await loop.run_in_executor(None, _sync_insert)
        except Exception as e:
            logger.error("Error creating calendar event '%s': %s", summary, e)
            raise

    async def patch_event(
        self,
        event_id: str,
        patch_data: Dict[str, Any],
        calendar_id: str = "primary",
    ) -> Dict[str, Any]:
        """
        Updates specific fields of an existing event.
        """
        loop = asyncio.get_running_loop()

        def _sync_patch() -> Dict[str, Any]:
            svc = self._get_sync_service()
            return svc.events().patch(
                calendarId=calendar_id,
                eventId=event_id,
                body=patch_data,
            ).execute()

        try:
            return await loop.run_in_executor(None, _sync_patch)
        except Exception as e:
            logger.error("Error patching event %s: %s", event_id, e)
            raise

    async def delete_event(
        self,
        event_id: str,
        calendar_id: str = "primary",
    ) -> bool:
        """
        Deletes an event from the calendar.
        """
        loop = asyncio.get_running_loop()

        def _sync_delete() -> bool:
            svc = self._get_sync_service()
            svc.events().delete(calendarId=calendar_id, eventId=event_id).execute()
            return True

        try:
            return await loop.run_in_executor(None, _sync_delete)
        except Exception as e:
            logger.error("Error deleting event %s: %s", event_id, e)
            raise

    async def get_calendar_info(self, calendar_id: str = "primary") -> Dict[str, Any]:
        """
        Retrieves primary calendar metadata (e.g. user email address and time zone).
        """
        loop = asyncio.get_running_loop()

        def _sync_info() -> Dict[str, Any]:
            svc = self._get_sync_service()
            return svc.calendars().get(calendarId=calendar_id).execute()

        try:
            return await loop.run_in_executor(None, _sync_info)
        except Exception as e:
            logger.error("Error getting calendar info: %s", e)
            raise
