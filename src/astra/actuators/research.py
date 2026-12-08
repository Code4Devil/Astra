"""
Web Research Actuator for Astra 2.0.

Provides tool interface for grounded web search, page retrieval,
and multi-source synthesis with citations.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from astra.actuators.base import BaseActuator
from astra.research.service import WebResearchService

logger = logging.getLogger("astra.actuators.research")


class ResearchActuator(BaseActuator):
    """
    Executes web research commands (research, search, read_page).
    """

    name: str = "web_research"

    def __init__(self, service: Optional[WebResearchService] = None) -> None:
        super().__init__()
        self.service = service or WebResearchService()

    async def execute(self, action: str, parameters: Dict[str, Any]) -> Dict[str, Any]:
        """
        Executes a web research tool action.
        """
        clean_action = str(parameters.get("action") or action or "research").lower().strip()

        try:
            if clean_action in ("research", "synthesize", "deep_search"):
                query = str(parameters.get("query", "")).strip()
                max_sources = int(parameters.get("max_sources", 3))
                save_mem = bool(parameters.get("save_to_memory", False))

                return await self.service.research(
                    query=query,
                    max_sources=max_sources,
                    save_to_memory=save_mem,
                )

            elif clean_action in ("search", "find"):
                query = str(parameters.get("query", "")).strip()
                limit = int(parameters.get("limit", parameters.get("max_results", 5)))

                return await self.service.search(query=query, max_results=limit)

            elif clean_action in ("read_page", "fetch", "read_url"):
                url = str(parameters.get("url", "")).strip()
                max_length = int(parameters.get("max_length", 4000))

                return await self.service.read_page(url=url, max_length=max_length)

            else:
                return {
                    "status": "error",
                    "message": f"Unsupported web research action: '{clean_action}'. Supported: research, search, read_page.",
                }

        except Exception as e:
            logger.error("Research actuator error: %s", e, exc_info=True)
            return {"status": "error", "message": str(e)}
