"""
Notification Actuator for Astra 2.0.

Provides tool interface for smart notification dispatch,
history tracking, deduplication, and quiet hours control.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from astra.actuators.base import BaseActuator
from astra.desktop.notifications import SmartNotificationManager

logger = logging.getLogger("astra.actuators.notifications")


class NotificationActuator(BaseActuator):
    """
    Executes smart notification commands (send, list, mark_read, clear, quiet_hours).
    """

    name: str = "notification_control"

    def __init__(self, manager: Optional[SmartNotificationManager] = None) -> None:
        super().__init__()
        self.manager = manager or SmartNotificationManager()

    async def execute(self, action: str, parameters: Dict[str, Any]) -> Dict[str, Any]:
        """
        Executes a notification tool action.
        """
        clean_action = str(parameters.get("action") or action or "send").lower().strip()

        try:
            if clean_action == "send":
                title = parameters.get("title", "")
                body = parameters.get("body", "")
                priority = parameters.get("priority")
                target = parameters.get("target")
                category = parameters.get("category", "general")
                force = parameters.get("force_delivery", False)
                announce = parameters.get("announce_voice", False)
                icon = parameters.get("icon", "dialog-information")

                return await self.manager.send_notification(
                    title=title,
                    body=body,
                    priority=priority,
                    target=target,
                    category=category,
                    force_delivery=force,
                    announce_voice=announce,
                    icon=icon,
                )

            elif clean_action in ("list", "history", "get"):
                limit = int(parameters.get("limit", 20))
                unread_only = bool(parameters.get("unread_only", False))
                priority = parameters.get("priority")
                category = parameters.get("category")

                items = self.manager.list_notifications(
                    limit=limit,
                    unread_only=unread_only,
                    priority=priority,
                    category=category,
                )
                return {
                    "status": "success",
                    "count": len(items),
                    "notifications": items,
                }

            elif clean_action in ("mark_read", "read"):
                notif_id = parameters.get("notification_id")
                return self.manager.mark_as_read(notification_id=notif_id)

            elif clean_action in ("clear", "clear_history"):
                return self.manager.clear_history()

            elif clean_action in ("status", "get_status"):
                return self.manager.get_status()

            elif clean_action in ("set_quiet_hours", "quiet_hours"):
                enabled = parameters.get("enabled")
                start_time = parameters.get("start_time")
                end_time = parameters.get("end_time")
                return self.manager.set_quiet_hours(
                    enabled=enabled,
                    start_time=start_time,
                    end_time=end_time,
                )

            else:
                return {
                    "status": "error",
                    "message": f"Unsupported notification action: '{clean_action}'. Supported: send, list, mark_read, clear, status, set_quiet_hours.",
                }

        except Exception as e:
            logger.error("Notification actuator error: %s", e, exc_info=True)
            return {"status": "error", "message": str(e)}
