"""
Desktop Control Package for Astra 2.0.
"""

from astra.desktop.hyprland_ipc import HyprlandIPC
from astra.desktop.system_control import SystemControl
from astra.desktop.manager import DesktopManager
from astra.desktop.mpris import MPRISClient
from astra.desktop.file_intelligence import FileIntelligence

__all__ = ["HyprlandIPC", "SystemControl", "DesktopManager", "MPRISClient", "FileIntelligence"]
