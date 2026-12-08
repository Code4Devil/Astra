"""
Base Actuator Interface for Astra 2.0.

Defines the contract for sandboxed computer control actuators.
"""

from __future__ import annotations

import abc
from typing import Any, Dict


class BaseActuator(abc.ABC):
    """Abstract base class for all computer control actuators."""

    name: str = "base_actuator"

    @abc.abstractmethod
    async def execute(self, tool_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Executes a cleared tool action with validated parameters.
        Returns a JSON-serializable dictionary with execution results.
        """
        raise NotImplementedError
