"""
Daily Briefing Actuator for Astra 2.0.

Provides tool interface for generating on-demand briefings,
viewing schedule status, and configuring daily briefing schedules.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from astra.actuators.base import BaseActuator
from astra.services.briefing import DailyBriefingService

logger = logging.getLogger("astra.actuators.briefing")


class BriefingActuator(BaseActuator):
    """
    Executes briefing commands (generate, schedule, status, cancel).
    """

    name: str = "briefing_control"

    def __init__(self, service: Optional[DailyBriefingService] = None) -> None:
        super().__init__()
        self.service = service or DailyBriefingService()

    async def execute(self, action: str, parameters: Dict[str, Any]) -> Dict[str, Any]:
        """
        Executes a daily briefing tool action.
        """
        clean_action = str(parameters.get("action") or action or "generate").lower().strip()

        try:
            if clean_action in ("generate", "get", "read", "briefing", "today"):
                fmt = str(parameters.get("format", "markdown")).lower().strip()
                announce = bool(parameters.get("announce", False))
                briefing = await self.service.compile_briefing()

                if announce and self.service.voice:
                    try:
                        if hasattr(self.service.voice, "speak"):
                            await self.service.voice.speak(briefing["spoken"])
                    except Exception as e:
                        logger.warning("Failed voice delivery for briefing: %s", e)

                if fmt == "spoken":
                    return {
                        "status": "success",
                        "format": "spoken",
                        "summary": briefing["spoken"],
                    }
                elif fmt == "json":
                    return {
                        "status": "success",
                        "format": "json",
                        "data": briefing["data"],
                    }
                else:
                    return {
                        "status": "success",
                        "format": "markdown",
                        "summary": briefing["markdown"],
                        "spoken": briefing["spoken"],
                    }

            elif clean_action in ("schedule", "set_schedule"):
                time_str = parameters.get("schedule_time") or parameters.get("time", "08:30")
                auto_announce = bool(parameters.get("auto_announce", False))
                return self.service.set_schedule(
                    enabled=True,
                    schedule_time=time_str,
                    auto_announce=auto_announce,
                )

            elif clean_action in ("status", "schedule_status"):
                return self.service.get_schedule_status()

            elif clean_action in ("cancel", "disable", "stop"):
                return self.service.set_schedule(enabled=False)

            else:
                return {
                    "status": "error",
                    "message": f"Unsupported briefing action: '{clean_action}'. Supported: generate, schedule, status, cancel.",
                }

        except Exception as e:
            logger.error("Briefing actuator error: %s", e, exc_info=True)
            return {"status": "error", "message": str(e)}
