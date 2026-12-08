"""Data models shared by Astra's computer-control subsystem."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Optional, Tuple


@dataclass(frozen=True)
class ElementRef:
    """A stable-enough reference to an accessibility element.

    AT-SPI does not expose durable element IDs, so a reference records the
    application, the child-index path from the application root, and the role
    and name observed when the reference was created. Resolution re-walks the
    path and re-checks the role/name before acting, which turns a changed UI
    into a clean "stale reference" instead of a click on the wrong control.
    """

    app: str
    pid: Optional[int]
    path: Tuple[int, ...]
    role: str
    name: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "app": self.app,
            "pid": self.pid,
            "path": list(self.path),
            "role": self.role,
            "name": self.name,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ElementRef":
        return cls(
            app=str(data.get("app") or ""),
            pid=data.get("pid"),
            path=tuple(int(i) for i in data.get("path") or ()),
            role=str(data.get("role") or ""),
            name=str(data.get("name") or ""),
        )


@dataclass
class ActionResult:
    """Outcome of a semantic action, suitable for tool output and logging."""

    status: str
    reason: str = ""
    message: str = ""
    element: Optional[Dict[str, Any]] = None
    detail: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        payload: Dict[str, Any] = {"status": self.status}
        if self.reason:
            payload["reason"] = self.reason
        if self.message:
            payload["message"] = self.message
        if self.element is not None:
            payload["element"] = self.element
        if self.detail:
            payload.update(self.detail)
        return payload
