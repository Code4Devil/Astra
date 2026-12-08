"""
Integration Manager for Astra 2.0.

Coordinates the lifecycle, discovery, and health diagnostics of all external integrations
(Android Phone/KDE Connect, Google Calendar, Gmail, Notifications).
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, List, Optional

from astra.config.settings import AstraSettings, get_settings
from astra.events.bus import AsyncEventBus
from astra.integrations.base import BaseIntegration

logger = logging.getLogger("astra.integrations.manager")


class IntegrationManager:
    """
    Central coordinator orchestrating all external ecosystem integrations.
    Allows Astra core and reasoning engine to interact with real-world services.
    """

    def __init__(
        self,
        event_bus: Optional[AsyncEventBus] = None,
        settings: Optional[AstraSettings] = None,
    ) -> None:
        self.event_bus = event_bus or AsyncEventBus()
        self.settings = settings or get_settings()
        self._integrations: Dict[str, BaseIntegration] = {}
        self._is_running: bool = False

    @property
    def is_running(self) -> bool:
        return self._is_running

    def register(self, integration: BaseIntegration) -> None:
        """Registers an integration instance."""
        self._integrations[integration.name] = integration
        logger.info("Registered integration: '%s'", integration.name)

    def get(self, name: str) -> Optional[BaseIntegration]:
        """Retrieves an integration by name."""
        return self._integrations.get(name)

    async def initialize_all(self) -> Dict[str, bool]:
        """Initializes all registered integrations concurrently."""
        self._is_running = True
        logger.info("Initializing %d Astra integration(s)...", len(self._integrations))
        results: Dict[str, bool] = {}

        tasks = []
        names = []
        for name, integ in self._integrations.items():
            names.append(name)
            tasks.append(integ.initialize())

        if tasks:
            outcomes = await asyncio.gather(*tasks, return_exceptions=True)
            for name, outcome in zip(names, outcomes):
                if isinstance(outcome, Exception):
                    logger.error("Integration '%s' failed initialization: %s", name, outcome)
                    results[name] = False
                else:
                    results[name] = bool(outcome)

        return results

    async def shutdown_all(self) -> None:
        """Gracefully shuts down all integrations."""
        logger.info("Shutting down %d Astra integration(s)...", len(self._integrations))
        tasks = [integ.shutdown() for integ in self._integrations.values()]
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._is_running = False
        logger.info("All integrations stopped.")

    async def get_all_health(self) -> Dict[str, Dict[str, Any]]:
        """Collects health diagnostics across all integrations."""
        diagnostics: Dict[str, Dict[str, Any]] = {}
        for name, integ in self._integrations.items():
            try:
                diagnostics[name] = await integ.health_check()
            except Exception as e:
                diagnostics[name] = {
                    "status": "error",
                    "error": str(e),
                    "connected": False,
                }
        return diagnostics
