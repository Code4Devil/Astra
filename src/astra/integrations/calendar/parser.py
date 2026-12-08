"""
Natural Language Date, Time, and Schedule Parser for Google Calendar Integration.

Parses human expressions ("tomorrow at 3 PM", "next Monday at 10 AM", "today from 2 to 4 PM")
into timezone-aware ISO 8601 timestamps and calendar event time ranges.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
import logging
import re
from typing import Any, Dict, Optional, Tuple
from dateutil import tz
from dateutil.parser import parse as dateutil_parse

logger = logging.getLogger("astra.integrations.calendar.parser")


def get_local_timezone() -> tz.tzfile:
    """Returns the local system timezone or default Asia/Kolkata fallback."""
    local_tz = tz.tzlocal()
    if local_tz is not None:
        return local_tz
    return tz.gettz("Asia/Kolkata")


class CalendarDateTimeParser:
    """
    Parses conversational date/time requests into ISO 8601 strings.
    """

    def __init__(self, default_tz: Optional[tz.tzfile] = None) -> None:
        self.tz = default_tz or get_local_timezone()

    def now(self) -> datetime:
        """Returns current timezone-aware datetime."""
        return datetime.now(self.tz)

    def parse_time_range(
        self,
        query: str,
    ) -> Tuple[datetime, datetime]:
        """
        Parses relative schedule expressions (e.g., 'today', 'tomorrow', 'this week',
        'next week', 'upcoming', 'this weekend') into (time_min, time_max).
        """
        text = (query or "").lower().strip()
        now = self.now()
        start_of_today = datetime.combine(now.date(), time.min, tzinfo=self.tz)
        end_of_today = datetime.combine(now.date(), time.max, tzinfo=self.tz)

        if "tomorrow" in text:
            start = start_of_today + timedelta(days=1)
            end = end_of_today + timedelta(days=1)
            return start, end

        if "yesterday" in text:
            start = start_of_today - timedelta(days=1)
            end = end_of_today - timedelta(days=1)
            return start, end

        if "this week" in text:
            # Start of current week (Monday) to Sunday end
            weekday = now.weekday()  # 0 = Monday
            start = start_of_today - timedelta(days=weekday)
            end = datetime.combine(start.date() + timedelta(days=6), time.max, tzinfo=self.tz)
            return start, end

        if "next week" in text:
            weekday = now.weekday()
            start = start_of_today + timedelta(days=(7 - weekday))
            end = datetime.combine(start.date() + timedelta(days=6), time.max, tzinfo=self.tz)
            return start, end

        if "this weekend" in text or "weekend" in text:
            # Saturday & Sunday
            weekday = now.weekday()
            sat_offset = (5 - weekday) % 7
            start = start_of_today + timedelta(days=sat_offset)
            end = datetime.combine(start.date() + timedelta(days=1), time.max, tzinfo=self.tz)
            return start, end

        # Default to today: from start of today until end of day (or up to 7 days if generic upcoming)
        if "upcoming" in text or "next" in text or "week" in text:
            return start_of_today, start_of_today + timedelta(days=7)

        return start_of_today, end_of_today

    def parse_event_timing(
        self,
        start_str: str,
        end_str: Optional[str] = None,
        duration_minutes: int = 60,
    ) -> Tuple[datetime, datetime]:
        """
        Parses start and end timestamps from strings.
        If end_str is not provided, computes end = start + duration_minutes.
        """
        now = self.now()
        start_dt = self._parse_single_datetime(start_str, default_date=now.date())

        if end_str:
            end_dt = self._parse_single_datetime(end_str, default_date=start_dt.date())
            # Ensure end is after start
            if end_dt <= start_dt:
                end_dt = start_dt + timedelta(minutes=duration_minutes)
        else:
            end_dt = start_dt + timedelta(minutes=duration_minutes)

        return start_dt, end_dt

    def _parse_single_datetime(self, text: str, default_date: Optional[date] = None) -> datetime:
        """
        Parses a single datetime string, handling conversational day references.
        """
        raw = (text or "").strip()
        if not raw:
            return self.now()

        # Check ISO format first
        try:
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=self.tz)
            return parsed
        except Exception:
            pass

        now = self.now()
        ref_date = default_date or now.date()
        lowered = raw.lower()

        # Handle conversational days
        day_offset = 0
        if "tomorrow" in lowered:
            day_offset = 1
            lowered = lowered.replace("tomorrow", "").strip()
        elif "today" in lowered:
            day_offset = 0
            lowered = lowered.replace("today", "").strip()
        elif "day after tomorrow" in lowered:
            day_offset = 2
            lowered = lowered.replace("day after tomorrow", "").strip()

        # Handle day of week (e.g., 'next monday', 'this friday', 'wednesday')
        days_map = {
            "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3,
            "friday": 4, "saturday": 5, "sunday": 6
        }
        for day_name, target_weekday in days_map.items():
            if day_name in lowered:
                cur_weekday = now.weekday()
                days_ahead = (target_weekday - cur_weekday) % 7
                if days_ahead == 0 and "next" in lowered:
                    days_ahead = 7
                elif days_ahead == 0 and now.hour >= 18:
                    days_ahead = 7
                elif days_ahead == 0 and "this" not in lowered:
                    days_ahead = 7
                day_offset = days_ahead
                lowered = re.sub(rf"\b(next|this)?\s*{day_name}\b", "", lowered).strip()
                break

        target_date = ref_date + timedelta(days=day_offset)

        # Handle time expressions e.g. 'at 3pm', '3:30 pm', '15:00', 'in 2 hours'
        in_match = re.search(r"\bin\s+(\d+)\s*(hour|hours|hr|hrs|minute|minutes|min|mins)\b", lowered)
        if in_match:
            amount = int(in_match.group(1))
            unit = in_match.group(2)
            if "hour" in unit or "hr" in unit:
                return now + timedelta(hours=amount)
            else:
                return now + timedelta(minutes=amount)

        # Clean words like 'at', 'on', 'from'
        time_part = re.sub(r"\b(at|on|from)\b", "", lowered).strip()

        if time_part:
            try:
                # Use dateutil parser with fuzzy match
                dt = dateutil_parse(time_part, fuzzy=True, default=datetime.combine(target_date, time(9, 0)))
                # Combine target_date and parsed time
                combined = datetime.combine(target_date, dt.time(), tzinfo=self.tz)
                # If target was today and parsed time is already past, and no day word was specified, assume next day
                if day_offset == 0 and combined < now and "today" not in raw.lower():
                    combined += timedelta(days=1)
                return combined
            except Exception as e:
                logger.debug("dateutil_parse failed for '%s': %s", time_part, e)

        # Default to 9:00 AM on target_date
        return datetime.combine(target_date, time(9, 0), tzinfo=self.tz)

    def format_event_for_speech(self, event: Dict[str, Any]) -> str:
        """
        Formats a Google Calendar event dictionary into a clean spoken sentence.
        """
        summary = event.get("summary") or "Untitled Event"
        start_raw = event.get("start", {}).get("dateTime") or event.get("start", {}).get("date")
        if not start_raw:
            return summary

        try:
            if "T" in start_raw:
                dt = datetime.fromisoformat(start_raw.replace("Z", "+00:00")).astimezone(self.tz)
                time_str = dt.strftime("%I:%M %p").lstrip("0")
                date_str = dt.strftime("%A, %b %d")
                return f"**{summary}** on {date_str} at {time_str}"
            else:
                # All-day event
                dt = datetime.strptime(start_raw, "%Y-%m-%d")
                return f"**{summary}** (All Day, {dt.strftime('%A, %b %d')})"
        except Exception:
            return summary
