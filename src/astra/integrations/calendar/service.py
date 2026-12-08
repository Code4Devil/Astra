"""
High-Level Google Calendar Integration Service for Astra 2.0.

Orchestrates authentication, Google Calendar API operations,
natural language date parsing, and spoken formatting.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from astra.integrations.calendar.auth import GoogleCalendarAuth
from astra.integrations.calendar.client import GoogleCalendarClient
from astra.integrations.calendar.parser import CalendarDateTimeParser

logger = logging.getLogger("astra.integrations.calendar.service")


class GoogleCalendarService:
    """
    Service coordinating Google Calendar operations with Astra.
    """

    def __init__(
        self,
        auth: Optional[GoogleCalendarAuth] = None,
        client: Optional[GoogleCalendarClient] = None,
        parser: Optional[CalendarDateTimeParser] = None,
    ) -> None:
        self.auth = auth or GoogleCalendarAuth()
        self.client = client or GoogleCalendarClient(auth=self.auth)
        self.parser = parser or CalendarDateTimeParser()

    async def get_status(self) -> Dict[str, Any]:
        """
        Returns the authorization and connectivity state of Google Calendar.
        """
        is_cfg = self.auth.is_configured()
        is_auth = self.auth.is_authenticated()

        if not is_cfg:
            return {
                "status": "not_configured",
                "configured": False,
                "authenticated": False,
                "summary": (
                    "Google Calendar credentials not found. To link your Google account, "
                    f"place your OAuth Client ID JSON at '{self.auth.credentials_path}'."
                ),
            }

        if not is_auth:
            return {
                "status": "unauthorized",
                "configured": True,
                "authenticated": False,
                "summary": "Google Calendar is configured but needs authorization. Run the OAuth login to connect.",
            }

        try:
            info = await self.client.get_calendar_info()
            email = info.get("id") or info.get("summary") or "Primary"
            tz_str = info.get("timeZone") or "Local"
            return {
                "status": "online",
                "configured": True,
                "authenticated": True,
                "email": email,
                "timezone": tz_str,
                "summary": f"Google Calendar connected ({email}).",
            }
        except Exception as e:
            return {
                "status": "error",
                "configured": True,
                "authenticated": True,
                "summary": f"Connected, but failed querying calendar: {e}",
            }

    async def get_today_schedule(self) -> Dict[str, Any]:
        """
        Retrieves all events scheduled for today.
        """
        if not self.auth.is_authenticated():
            return {
                "status": "unauthorized",
                "message": "Google Calendar is not linked. Please authorize your Google account first.",
                "events": [],
            }

        start_dt, end_dt = self.parser.parse_time_range("today")
        try:
            raw_events = await self.client.list_events(time_min=start_dt, time_max=end_dt, max_results=20)
            formatted = []
            for ev in raw_events:
                formatted.append({
                    "id": ev.get("id"),
                    "summary": ev.get("summary") or "Untitled Event",
                    "start": ev.get("start", {}).get("dateTime") or ev.get("start", {}).get("date"),
                    "end": ev.get("end", {}).get("dateTime") or ev.get("end", {}).get("date"),
                    "description": ev.get("description", ""),
                    "location": ev.get("location", ""),
                    "spoken": self.parser.format_event_for_speech(ev),
                })

            count = len(formatted)
            if count == 0:
                summary_msg = "You have no events or meetings scheduled for today, Boss. Your calendar is clear!"
            else:
                items_text = ", ".join(ev["spoken"] for ev in formatted[:3])
                if count > 3:
                    items_text += f", plus {count - 3} more"
                summary_msg = f"You have {count} event{'s' if count > 1 else ''} today: {items_text}."

            return {
                "status": "success",
                "count": count,
                "events": formatted,
                "summary": summary_msg,
            }
        except Exception as e:
            return {"status": "error", "message": f"Failed fetching today's schedule: {e}", "events": []}

    async def list_events(
        self,
        date_range: Optional[str] = None,
        limit: int = 10,
    ) -> Dict[str, Any]:
        """
        Lists events matching a conversational time range ('tomorrow', 'this week', etc.).
        """
        if not self.auth.is_authenticated():
            return {
                "status": "unauthorized",
                "message": "Google Calendar is not linked. Please authorize your Google account first.",
                "events": [],
            }

        start_dt, end_dt = self.parser.parse_time_range(date_range or "upcoming")
        try:
            raw_events = await self.client.list_events(time_min=start_dt, time_max=end_dt, max_results=limit)
            formatted = []
            for ev in raw_events:
                formatted.append({
                    "id": ev.get("id"),
                    "summary": ev.get("summary") or "Untitled Event",
                    "start": ev.get("start", {}).get("dateTime") or ev.get("start", {}).get("date"),
                    "end": ev.get("end", {}).get("dateTime") or ev.get("end", {}).get("date"),
                    "description": ev.get("description", ""),
                    "location": ev.get("location", ""),
                    "spoken": self.parser.format_event_for_speech(ev),
                })

            count = len(formatted)
            range_label = date_range or "upcoming"
            if count == 0:
                summary_msg = f"No events found for {range_label}."
            else:
                items_text = "; ".join(ev["spoken"] for ev in formatted[:4])
                summary_msg = f"Found {count} event{'s' if count > 1 else ''} for {range_label}: {items_text}."

            return {
                "status": "success",
                "count": count,
                "range": range_label,
                "events": formatted,
                "summary": summary_msg,
            }
        except Exception as e:
            return {"status": "error", "message": f"Failed listing events: {e}", "events": []}

    async def create_event(
        self,
        summary: str,
        start_time: str,
        end_time: Optional[str] = None,
        duration_minutes: int = 60,
        description: Optional[str] = None,
        location: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Creates a new event on Google Calendar from natural language timing.
        """
        if not self.auth.is_authenticated():
            return {
                "status": "unauthorized",
                "message": "Google Calendar is not linked. Please authorize your Google account first.",
            }

        if not summary:
            return {"status": "error", "message": "Event title or summary is required."}

        try:
            start_dt, end_dt = self.parser.parse_event_timing(
                start_str=start_time,
                end_str=end_time,
                duration_minutes=duration_minutes,
            )

            res = await self.client.create_event(
                summary=summary,
                start_time=start_dt,
                end_time=end_dt,
                description=description,
                location=location,
            )

            time_str = start_dt.strftime("%A, %b %d at %I:%M %p").replace(" 0", " ")
            return {
                "status": "success",
                "event_id": res.get("id"),
                "summary": summary,
                "start": start_dt.isoformat(),
                "end": end_dt.isoformat(),
                "html_link": res.get("htmlLink", ""),
                "message": f"Created '{summary}' on your calendar for {time_str}.",
            }
        except Exception as e:
            return {"status": "error", "message": f"Failed creating event: {e}"}

    async def update_event(
        self,
        event_id: Optional[str] = None,
        summary: Optional[str] = None,
        new_summary: Optional[str] = None,
        new_start_time: Optional[str] = None,
        new_end_time: Optional[str] = None,
        duration_minutes: int = 60,
        new_description: Optional[str] = None,
        new_location: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Updates an existing event by ID or title lookup.
        """
        if not self.auth.is_authenticated():
            return {
                "status": "unauthorized",
                "message": "Google Calendar is not linked. Please authorize your Google account first.",
            }

        target_id = event_id
        if not target_id and summary:
            # Look up matching upcoming event by title
            evs = await self.list_events(date_range="upcoming", limit=20)
            for ev in evs.get("events", []):
                if summary.lower() in ev.get("summary", "").lower():
                    target_id = ev.get("id")
                    break

        if not target_id:
            return {
                "status": "error",
                "message": f"Could not find an event matching '{summary or event_id}' to update.",
            }

        patch_body: Dict[str, Any] = {}
        if new_summary:
            patch_body["summary"] = new_summary
        if new_description is not None:
            patch_body["description"] = new_description
        if new_location is not None:
            patch_body["location"] = new_location

        if new_start_time:
            start_dt, end_dt = self.parser.parse_event_timing(
                start_str=new_start_time,
                end_str=new_end_time,
                duration_minutes=duration_minutes,
            )
            patch_body["start"] = {"dateTime": start_dt.isoformat()}
            patch_body["end"] = {"dateTime": end_dt.isoformat()}

        if not patch_body:
            return {"status": "error", "message": "No new event details provided to update."}

        try:
            res = await self.client.patch_event(event_id=target_id, patch_data=patch_body)
            updated_title = res.get("summary") or summary or "Event"
            return {
                "status": "success",
                "event_id": target_id,
                "summary": updated_title,
                "message": f"Updated event '{updated_title}' on your calendar.",
            }
        except Exception as e:
            return {"status": "error", "message": f"Failed updating event: {e}"}

    async def delete_event(
        self,
        event_id: Optional[str] = None,
        summary: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Deletes a calendar event by ID or title lookup.
        """
        if not self.auth.is_authenticated():
            return {
                "status": "unauthorized",
                "message": "Google Calendar is not linked. Please authorize your Google account first.",
            }

        target_id = event_id
        target_name = summary or "Event"
        if not target_id and summary:
            # Find matching upcoming event by title
            evs = await self.list_events(date_range="upcoming", limit=20)
            for ev in evs.get("events", []):
                if summary.lower() in ev.get("summary", "").lower():
                    target_id = ev.get("id")
                    target_name = ev.get("summary", summary)
                    break

        if not target_id:
            return {
                "status": "error",
                "message": f"Could not find an upcoming event matching '{summary or event_id}' to delete.",
            }

        try:
            await self.client.delete_event(event_id=target_id)
            return {
                "status": "success",
                "event_id": target_id,
                "summary": target_name,
                "message": f"Deleted event '{target_name}' from your Google Calendar.",
            }
        except Exception as e:
            return {"status": "error", "message": f"Failed deleting event: {e}"}
