"""
Google Calendar Actuator for Astra 2.0.

Dispatches validated calendar_control tool actions to GoogleCalendarService.
Governed by SecurityGateway (Tier 0 for querying/listing schedule, Tier 1 for event creation, Tier 2 for deletion).
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from astra.actuators.base import BaseActuator
from astra.integrations.calendar.service import GoogleCalendarService

logger = logging.getLogger("astra.actuators.calendar")


class CalendarActuator(BaseActuator):
    """
    Actuator executing Google Calendar schedule and event operations.
    """

    name: str = "calendar_actuator"

    def __init__(self, service: Optional[GoogleCalendarService] = None) -> None:
        self.service = service or GoogleCalendarService()

    async def execute(self, tool_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Executes a cleared calendar_control action.
        """
        action = arguments.get("action", "get_today_schedule")
        summary = arguments.get("summary") or ""
        start_time = arguments.get("start_time") or ""
        end_time = arguments.get("end_time") or ""
        duration_minutes = int(arguments.get("duration_minutes") or 60)
        event_id = arguments.get("event_id") or ""
        description = arguments.get("description")
        location = arguments.get("location")
        date_range = arguments.get("date_range") or arguments.get("range") or ""
        limit = int(arguments.get("limit") or 10)

        logger.info("Executing Calendar action '%s' (summary='%s', range='%s')", action, summary, date_range)

        try:
            if action == "get_status":
                return await self.service.get_status()

            elif action == "get_today_schedule":
                return await self.service.get_today_schedule()

            elif action == "list_events":
                return await self.service.list_events(date_range=date_range, limit=limit)

            elif action == "create_event":
                if not summary:
                    return {"status": "error", "message": "Event summary/title is required to create a calendar event."}
                if not start_time:
                    return {"status": "error", "message": "Start time or date is required to create a calendar event."}
                return await self.service.create_event(
                    summary=summary,
                    start_time=start_time,
                    end_time=end_time or None,
                    duration_minutes=duration_minutes,
                    description=description,
                    location=location,
                )

            elif action == "update_event":
                new_summary = arguments.get("new_summary")
                new_start = arguments.get("new_start_time")
                new_end = arguments.get("new_end_time")
                new_desc = arguments.get("new_description")
                new_loc = arguments.get("new_location")

                return await self.service.update_event(
                    event_id=event_id or None,
                    summary=summary or None,
                    new_summary=new_summary,
                    new_start_time=new_start,
                    new_end_time=new_end,
                    duration_minutes=duration_minutes,
                    new_description=new_desc,
                    new_location=new_loc,
                )

            elif action == "delete_event":
                if not event_id and not summary:
                    return {"status": "error", "message": "Event ID or event title is required to delete a calendar event."}
                return await self.service.delete_event(
                    event_id=event_id or None,
                    summary=summary or None,
                )

            return {
                "status": "error",
                "message": f"Unknown calendar action: '{action}'",
            }
        except Exception as e:
            logger.error("Calendar actuator error on action '%s': %s", action, e)
            return {"status": "error", "message": str(e)}
