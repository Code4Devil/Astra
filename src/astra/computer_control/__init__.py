"""Astra computer-use subsystem: semantic accessibility control (Phase 2)."""

from astra.computer_control.accessibility import (
    AccessibilityController,
    AccessibilityError,
    AccessibilityUnavailable,
    StaleElement,
)
from astra.computer_control.coordinates import (
    CoordinateError,
    MappedPoint,
    MonitorGeometry,
    ScreenMapper,
    map_bbox,
    map_point,
)
from astra.computer_control.models import ActionResult, ElementRef
from astra.computer_control.vision import (
    LocalVisionProvider,
    VisionError,
    VisionObservation,
    VisionPrivacyError,
    VisualCandidate,
    parse_vision_response,
)
from astra.computer_control.vision_controller import VisualController
from astra.computer_control.ydotool_backend import (
    YdotoolBackend,
    YdotoolInputBackend,
)

__all__ = [
    "AccessibilityController",
    "AccessibilityError",
    "AccessibilityUnavailable",
    "StaleElement",
    "ActionResult",
    "ElementRef",
    "CoordinateError",
    "MappedPoint",
    "MonitorGeometry",
    "ScreenMapper",
    "map_bbox",
    "map_point",
    "LocalVisionProvider",
    "VisionError",
    "VisionObservation",
    "VisionPrivacyError",
    "VisualCandidate",
    "parse_vision_response",
    "VisualController",
    "YdotoolBackend",
    "YdotoolInputBackend",
]
