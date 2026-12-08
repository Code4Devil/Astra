"""
Base Integration Interface for Astra 2.0.

Defines the abstract contract that all digital ecosystem integrations
(Phone, Calendar, Gmail, Notifications) must implement.
"""

from __future__ import annotations

import abc
import logging
from typing import Any, Dict, Optional

logger = logging.getLogger("astra.integrations.base")


class BaseIntegration(abc.ABC):
    """
    Abstract contract for external digital integrations in Astra.
    Guarantees lifecycle management, health inspection, and decoupled execution.
    """

    name: str = "base_integration"

    def __init__(self) -> None:
        self._is_initialized: bool = False
        self._is_connected: bool = False

    @property
    def is_initialized(self) -> bool:
        """Returns True if the integration has completed initial setup."""
        return self._is_initialized

    @property
    def is_connected(self) -> bool:
        """Returns True if the external service or device is actively reachable."""
        return self._is_connected

    @abc.abstractmethod
    async def initialize(self) -> bool:
        """
        Initializes background resources, connections, listeners, or credentials.
        Returns True if initialization succeeded, False otherwise.
        Must not raise unhandled exceptions.
        """
        raise NotImplementedError

    @abc.abstractmethod
    async def shutdown(self) -> None:
        """
        Gracefully releases resources, terminates background listeners,
        and disconnects sessions. Must be idempotent and safe to call multiple times.
        """
        raise NotImplementedError

    @abc.abstractmethod
    async def health_check(self) -> Dict[str, Any]:
        """
        Returns structured diagnostic information regarding connectivity,
        auth validity, and component status without leaking credentials.
        """
        raise NotImplementedError
