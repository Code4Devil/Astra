"""Screenshot → monitor-local → desktop coordinate mapping.

Hyprland reports monitor layout in *logical* coordinates (x, y, scale) while a
grim capture is in *physical* pixels. Vision models and OCR report pixels of
the screenshot. This module performs the validated conversion before any input
is sent, and rejects anything that cannot be mapped confidently instead of
guessing.

Capture model: visual control captures a single monitor by name (``grim -o``),
so pixels are monitor-local. That avoids mixed-scale full-layout ambiguity and
keeps the transform maths well-defined.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Tuple


class CoordinateError(ValueError):
    """Raised when a screenshot point cannot be mapped safely."""


@dataclass(frozen=True)
class MonitorGeometry:
    """One monitor from ``hyprctl -j monitors``."""

    name: str
    width: int
    height: int
    scale: float = 1.0
    x: int = 0
    y: int = 0
    transform: int = 0
    focused: bool = False

    @property
    def rotated(self) -> bool:
        return self.transform % 4 in (1, 3)

    @property
    def logical_width(self) -> float:
        """Logical width in the compositor's layout space."""
        physical = self.height if self.rotated else self.width
        return physical / self.scale

    @property
    def logical_height(self) -> float:
        physical = self.width if self.rotated else self.height
        return physical / self.scale

    def contains(self, x: float, y: float, tolerance: float = 0.0) -> bool:
        return (
            self.x - tolerance <= x <= self.x + self.logical_width + tolerance
            and self.y - tolerance <= y <= self.y + self.logical_height + tolerance
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "width": self.width,
            "height": self.height,
            "scale": self.scale,
            "x": self.x,
            "y": self.y,
            "transform": self.transform,
            "focused": self.focused,
            "logical_width": round(self.logical_width, 3),
            "logical_height": round(self.logical_height, 3),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "MonitorGeometry":
        return cls(
            name=str(data.get("name") or ""),
            width=int(data.get("width") or 0),
            height=int(data.get("height") or 0),
            scale=float(data.get("scale") or 1.0),
            x=int(data.get("x") or 0),
            y=int(data.get("y") or 0),
            transform=int(data.get("transform") or 0),
            focused=bool(data.get("focused")),
        )


@dataclass(frozen=True)
class MappedPoint:
    """A validated desktop coordinate derived from a screenshot pixel."""

    x: int
    y: int
    monitor: str
    local_x: float
    local_y: float
    scale: float
    transform: int

    def to_dict(self) -> Dict[str, Any]:
        return {
            "x": self.x,
            "y": self.y,
            "monitor": self.monitor,
            "local_x": round(self.local_x, 2),
            "local_y": round(self.local_y, 2),
            "scale": self.scale,
            "transform": self.transform,
        }


def _normalise(u: float, v: float, transform: int) -> Tuple[float, float]:
    """Maps a screenshot-normalized point into monitor-normalized space."""
    rotation = transform % 4
    if rotation == 0:
        nu, nv = u, v
    elif rotation == 1:  # 90°
        nu, nv = 1.0 - v, u
    elif rotation == 2:  # 180°
        nu, nv = 1.0 - u, 1.0 - v
    else:  # 270°
        nu, nv = v, 1.0 - u
    if transform >= 4:  # flipped variants mirror horizontally
        nu = 1.0 - nu
    return nu, nv


def map_point(
    px: float,
    py: float,
    screenshot_width: int,
    screenshot_height: int,
    monitor: MonitorGeometry,
    edge_tolerance: float = 1.0,
) -> MappedPoint:
    """Converts a screenshot pixel to validated desktop logical coordinates.

    Raises ``CoordinateError`` for non-positive screenshot dimensions or points
    outside the screenshot (with a one-pixel tolerance for box edges).
    """
    if screenshot_width <= 0 or screenshot_height <= 0:
        raise CoordinateError("Screenshot dimensions must be positive.")
    if monitor.width <= 0 or monitor.height <= 0 or monitor.scale <= 0:
        raise CoordinateError(f"Monitor '{monitor.name}' has invalid geometry.")
    if not (-edge_tolerance <= px <= screenshot_width + edge_tolerance):
        raise CoordinateError(
            f"x={px} is outside screenshot width {screenshot_width}."
        )
    if not (-edge_tolerance <= py <= screenshot_height + edge_tolerance):
        raise CoordinateError(
            f"y={py} is outside screenshot height {screenshot_height}."
        )

    px = min(max(px, 0.0), float(screenshot_width))
    py = min(max(py, 0.0), float(screenshot_height))
    nu, nv = _normalise(px / screenshot_width, py / screenshot_height, monitor.transform)

    local_x = nu * monitor.logical_width
    local_y = nv * monitor.logical_height
    desktop_x = monitor.x + local_x
    desktop_y = monitor.y + local_y

    if not monitor.contains(desktop_x, desktop_y, tolerance=1.0):
        raise CoordinateError(
            f"Mapped point ({desktop_x:.1f}, {desktop_y:.1f}) falls outside "
            f"monitor '{monitor.name}'."
        )

    return MappedPoint(
        x=int(round(desktop_x)),
        y=int(round(desktop_y)),
        monitor=monitor.name,
        local_x=local_x,
        local_y=local_y,
        scale=monitor.scale,
        transform=monitor.transform,
    )


def map_bbox(
    bbox: Dict[str, Any],
    screenshot_width: int,
    screenshot_height: int,
    monitor: MonitorGeometry,
) -> Dict[str, Any]:
    """Maps a bounding box's center, rejecting boxes outside the screenshot."""
    try:
        x = float(bbox["x"])
        y = float(bbox["y"])
        width = float(bbox["width"])
        height = float(bbox["height"])
    except (KeyError, TypeError, ValueError) as exc:
        raise CoordinateError(f"Invalid bounding box: {bbox!r}") from exc
    if width <= 0 or height <= 0:
        raise CoordinateError("Bounding box must have positive width and height.")
    if x < 0 or y < 0 or x + width > screenshot_width + 1 or y + height > screenshot_height + 1:
        raise CoordinateError(
            f"Bounding box {bbox!r} is outside {screenshot_width}x{screenshot_height}."
        )
    center = map_point(
        x + width / 2.0,
        y + height / 2.0,
        screenshot_width,
        screenshot_height,
        monitor,
    )
    return {
        "screenshot": {
            "x": int(round(x)),
            "y": int(round(y)),
            "width": int(round(width)),
            "height": int(round(height)),
        },
        "desktop": center.to_dict(),
    }


class ScreenMapper:
    """Monitor lookup and coordinate mapping across the whole layout."""

    def __init__(self, monitors: Iterable[MonitorGeometry]) -> None:
        self.monitors: List[MonitorGeometry] = [
            m for m in monitors if m.width > 0 and m.height > 0
        ]

    @classmethod
    def from_hyprctl(cls, raw: Iterable[Dict[str, Any]]) -> "ScreenMapper":
        return cls(MonitorGeometry.from_dict(item) for item in raw)

    def by_name(self, name: str) -> Optional[MonitorGeometry]:
        for monitor in self.monitors:
            if monitor.name == name:
                return monitor
        return None

    def focused(self) -> Optional[MonitorGeometry]:
        for monitor in self.monitors:
            if monitor.focused:
                return monitor
        return self.monitors[0] if self.monitors else None

    def by_id(self, monitor_id: Optional[int]) -> Optional[MonitorGeometry]:
        if monitor_id is None:
            return None
        for index, monitor in enumerate(self.monitors):
            if index == monitor_id:
                return monitor
        return None

    def resolve(
        self, name: Optional[str] = None, monitor_id: Optional[int] = None
    ) -> Optional[MonitorGeometry]:
        if name:
            return self.by_name(name)
        return self.by_id(monitor_id) or self.focused()

    def map(
        self,
        px: float,
        py: float,
        screenshot_width: int,
        screenshot_height: int,
        monitor_name: Optional[str] = None,
    ) -> MappedPoint:
        monitor = self.resolve(monitor_name)
        if monitor is None:
            raise CoordinateError(
                "No monitor geometry available for mapping."
                if not self.monitors
                else f"Unknown monitor '{monitor_name}'."
            )
        return map_point(px, py, screenshot_width, screenshot_height, monitor)
