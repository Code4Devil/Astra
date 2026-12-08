"""
Google Calendar Integration Package for Astra 2.0.

Provides OAuth 2.0 authentication, natural language scheduling,
and CRUD operations for Google Calendar.
"""

from astra.integrations.calendar.auth import GoogleCalendarAuth
from astra.integrations.calendar.client import GoogleCalendarClient
from astra.integrations.calendar.parser import CalendarDateTimeParser
from astra.integrations.calendar.service import GoogleCalendarService

__all__ = [
    "GoogleCalendarAuth",
    "GoogleCalendarClient",
    "CalendarDateTimeParser",
    "GoogleCalendarService",
]
