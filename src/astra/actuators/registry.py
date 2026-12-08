"""
Actuator Registry for Astra 2.0.

Centralizes discovery, instantiation, and binding of tool actuators
to the ReasoningEngine.
"""

from __future__ import annotations

import logging
from typing import Any, Callable, Dict, Optional, TYPE_CHECKING

from astra.actuators.app_launcher import AppLauncherActuator
from astra.actuators.briefing import BriefingActuator
from astra.actuators.calendar import CalendarActuator
from astra.actuators.filesystem import FilesystemActuator
from astra.actuators.git import GitActuator
from astra.actuators.gmail import GmailActuator
from astra.actuators.hyprland import HyprlandActuator
from astra.actuators.ide import IdeActuator
from astra.actuators.nixi import NixiActuator
from astra.actuators.notifications import NotificationActuator
from astra.actuators.phone import PhoneActuator
from astra.actuators.research import ResearchActuator
from astra.actuators.screen_control import ScreenControlActuator
from astra.actuators.spotify import SpotifyActuator
from astra.actuators.system import SystemActuator
from astra.actuators.terminal import TerminalActuator
from astra.security.emergency_stop import EmergencyStopManager

if TYPE_CHECKING:
    from astra.brain.reasoning import ReasoningEngine

logger = logging.getLogger(__name__)


class ActuatorRegistry:
    """
    Registry that coordinates all computer control actuators.
    """

    def __init__(
        self,
        emergency_stop: Optional[EmergencyStopManager] = None,
        nixi_service: Optional[Any] = None,
        phone_service: Optional[Any] = None,
        calendar_service: Optional[Any] = None,
        gmail_service: Optional[Any] = None,
        briefing_service: Optional[Any] = None,
        research_service: Optional[Any] = None,
    ) -> None:
        self.emergency_stop = emergency_stop
        self.app_launcher = AppLauncherActuator()
        self.filesystem = FilesystemActuator()
        self.hyprland = HyprlandActuator()
        self.screen = ScreenControlActuator()
        self.system = SystemActuator()
        self.terminal = TerminalActuator(emergency_stop=emergency_stop)
        self.spotify = SpotifyActuator()
        self.ide = IdeActuator(terminal=self.terminal)
        self.git = GitActuator()
        self.nixi = NixiActuator(service=nixi_service)
        self.phone = PhoneActuator(service=phone_service)
        self.calendar = CalendarActuator(service=calendar_service)
        self.gmail = GmailActuator(service=gmail_service)
        self.notification = NotificationActuator()
        self.briefing = BriefingActuator(service=briefing_service)
        self.research = ResearchActuator(service=research_service)

        self._executors: Dict[str, Callable[..., Any]] = {
            "app_launch": lambda name, args: self.app_launcher.execute(name, args),
            "filesystem_read": lambda name, args: self.filesystem.execute(name, args),
            "filesystem_write": lambda name, args: self.filesystem.execute(name, args),
            "filesystem_delete": lambda name, args: self.filesystem.execute(name, args),
            "file_search": lambda name, args: self.filesystem.execute(name, args),
            "document_read": lambda name, args: self.filesystem.execute(name, args),
            "file_metadata": lambda name, args: self.filesystem.execute(name, args),
            "hyprland_control": lambda name, args: self.hyprland.execute(name, args),
            "screen_control": lambda name, args: self.screen.execute(name, args),
            "linux_media_control": lambda name, args: self.system.execute(name, args),
            "terminal_execute": lambda name, args: self.terminal.execute(name, args),
            "git_control": lambda name, args: self.git.execute(name, args),
            "nixi_control": lambda name, args: self.nixi.execute(name, args),
            "phone_control": lambda name, args: self.phone.execute(name, args),
            "calendar_control": lambda name, args: self.calendar.execute(name, args),
            "gmail_control": lambda name, args: self.gmail.execute(name, args),
            "notification_control": lambda name, args: self.notification.execute(name, args),
            "briefing_control": lambda name, args: self.briefing.execute(name, args),
            "web_research": lambda name, args: self.research.execute(name, args),
            "spotify_control": lambda name, args: self.spotify.execute(name, args),
            "ide_control": lambda name, args: self.ide.execute(name, args),
        }

    def get_executor(self, tool_name: str) -> Optional[Callable[..., Any]]:
        """Returns the execution callable for the specified tool name."""
        return self._executors.get(tool_name)

    def register_all_with_engine(self, engine: ReasoningEngine) -> None:
        """Binds all actuators to the provided ReasoningEngine."""
        for tool_name, executor in self._executors.items():
            engine.register_tool_executor(tool_name, executor)
            logger.debug("Registered actuator for tool '%s'", tool_name)
        logger.info("Registered %d actuators with ReasoningEngine", len(self._executors))
