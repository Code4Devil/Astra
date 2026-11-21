"""
GUI Communication interface for Astra desktop user output.
"""

from typing import Any, Dict, Optional
from astra.communication.event_bus import get_event_bus, EventType
from astra.utils.logging import setup_logger

logger = setup_logger("astra.communication.gui")


class GUIOutput:
    """Manages visual outputs to user interface via the EventBus."""

    def __init__(self) -> None:
        self.event_bus = get_event_bus()

    def render_response(self, text: str, data: Optional[Dict[str, Any]] = None) -> None:
        logger.info(f"Rendering GUI response: text='{text}', data={data}")
        self.event_bus.publish_threadsafe(
            EventType.LLM_RESPONSE,
            {"response": text, "data": data or {}}
        )
