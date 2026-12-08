"""
Desktop Productivity Actuator for Astra 2.0.

Exposes Astra's to-do lists, water tracker, file shelf, keep-awake inhibitor,
timers, and reminders to the reasoning engine so they can be controlled
conversationally through voice or chat.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from astra.actuators.base import BaseActuator
from astra.services.nixi_service import NixiService

logger = logging.getLogger(__name__)


class NixiActuator(BaseActuator):
    """Actuator backing the `nixi_control` tool."""

    name: str = "nixi_control"

    def __init__(self, service: Optional[NixiService] = None) -> None:
        self.service = service or NixiService()

    async def execute(self, tool_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        if not self.service:
            return {"status": "error", "message": "Productivity service is unavailable."}

        action = (arguments.get("action") or "").strip()
        title = (arguments.get("title") or "").strip()
        query = (arguments.get("query") or title or "").strip()

        if action == "add_todo":
            if not title:
                return {"status": "error", "message": "A title is required to add a to-do."}
            item = self.service.add_todo(title)
            return {"status": "success", "message": f"Added '{title}' to your to-do list.", "item": item}

        if action == "list_todos":
            todos = self.service.get_todos()
            pending = [t for t in todos if not t.get("done")]
            return {"status": "success", "count": len(todos), "pending": len(pending), "todos": todos}

        if action == "complete_todo":
            match = self._find_todo(query, pending_only=True)
            if not match:
                return {"status": "error", "message": "No matching to-do item was found."}
            item = self.service.toggle_todo(match["id"])
            return {"status": "success", "message": f"Marked '{match.get('title')}' as done.", "item": item}

        if action == "delete_todo":
            match = self._find_todo(query, pending_only=False)
            if not match:
                return {"status": "error", "message": "No matching to-do item was found to delete."}
            self.service.delete_todo(match["id"])
            return {"status": "success", "message": f"Deleted '{match.get('title')}' from your to-do list."}

        if action == "log_water":
            data = self.service.log_water()
            return {
                "status": "success",
                "message": f"Logged a glass of water ({data.get('count')}/{data.get('target')}).",
                "water": data,
            }

        if action == "get_water":
            return {"status": "success", "water": self.service.get_water()}

        if action in ("set_timer", "set_reminder"):
            secs = self._duration_seconds(arguments)
            kind = "reminder" if action == "set_reminder" else "timer"
            label = title or ("Reminder" if kind == "reminder" else "Timer")
            item = self.service.start_timer(secs, label, kind)
            human = f"{round(secs / 60, 1):g} minute(s)" if secs >= 60 else f"{secs} seconds"
            noun = "Reminder" if kind == "reminder" else "Timer"
            return {"status": "success", "message": f"{noun} set for {human}: {label}", "timer": item}

        if action == "list_timers":
            return {"status": "success", "timers": self.service.list_timers()}

        if action == "cancel_timer":
            timers = self.service.list_timers()
            target = None
            if query:
                for t in timers:
                    if query.lower() in (t.get("label") or "").lower():
                        target = t
                        break
            if target is None and timers:
                target = timers[0]
            if not target:
                return {"status": "error", "message": "There are no active timers to cancel."}
            self.service.cancel_timer(target["id"])
            return {"status": "success", "message": f"Cancelled the '{target.get('label')}' timer."}

        if action == "set_caffeine":
            enable = arguments.get("enable")
            if enable is None:
                enable = True
            data = self.service.set_caffeine(int(arguments.get("minutes") or 60), bool(enable))
            message = "Keeping the PC awake." if data.get("active") else "Sleep is re-enabled."
            return {"status": "success", "message": message, "caffeine": data}

        if action == "get_status":
            return {
                "status": "success",
                "todos": self.service.get_todos(),
                "water": self.service.get_water(),
                "timers": self.service.list_timers(),
                "caffeine": self.service.get_caffeine_status(),
            }

        return {"status": "error", "message": f"Unsupported productivity action '{action}'."}

    def _duration_seconds(self, arguments: Dict[str, Any]) -> int:
        seconds = arguments.get("seconds")
        minutes = arguments.get("minutes")
        if seconds is not None:
            try:
                return max(1, int(float(seconds)))
            except (TypeError, ValueError):
                pass
        if minutes is not None:
            try:
                return max(1, int(float(minutes) * 60))
            except (TypeError, ValueError):
                pass
        return 300

    def _find_todo(self, query: str, pending_only: bool) -> Optional[Dict[str, Any]]:
        todos = self.service.get_todos()
        if not todos:
            return None
        if query:
            q = query.lower()
            for t in todos:
                if q in (t.get("title") or "").lower():
                    return t
        if pending_only:
            for t in todos:
                if not t.get("done"):
                    return t
            return None
        return todos[0]
