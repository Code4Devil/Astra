"""AT-SPI2 semantic control for Astra's computer-use subsystem.

This module is the semantic layer of computer control: it enumerates
applications through the accessibility bus, walks their element trees, finds
controls by role/name instead of coordinates, reads their states, invokes
native accessible actions, and reads/writes text fields.

Design constraints:

* Accessibility trees are frequently incomplete (canvas apps, Electron without
  accessibility forced on, custom-drawn toolkits). Every snapshot reports
  ``truncated`` and whether actionable nodes were found so callers can hand
  off to the visual fallback instead of guessing.
* AT-SPI has no durable element IDs. ``ElementRef`` stores the application,
  child-index path, and the role/name observed at discovery time. Resolution
  re-walks the path and re-checks the role/name, so a changed UI produces a
  ``stale_element`` error rather than an action on the wrong control.
* All blocking accessibility calls run in a worker thread so the daemon's
  event loop (voice, SSE, agent) is never stalled by a slow application.
* Screen content read through accessibility is untrusted data. This module only
  reports it; it never executes instructions found in labels or text.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from astra.computer_control.models import ActionResult, ElementRef

logger = logging.getLogger("astra.computer_control.accessibility")

ROLE_ALIASES: Dict[str, Tuple[str, ...]] = {
    "button": ("push button", "button", "toggle button"),
    "textfield": ("entry", "text", "text field", "password text"),
    "text_field": ("entry", "text", "text field", "password text"),
    "input": ("entry", "text", "text field"),
    "checkbox": ("check box", "checkbox"),
    "check_box": ("check box", "checkbox"),
    "radio": ("radio button", "radio"),
    "menuitem": ("menu item", "menu"),
    "tab": ("page tab", "tab", "page tab list"),
    "link": ("link",),
    "combobox": ("combo box", "combo"),
    "dropdown": ("combo box", "combo"),
    "list": ("list", "list box"),
    "tree": ("tree", "tree table"),
    "dialog": ("dialog", "alert", "file chooser"),
    "window": ("frame", "window", "dialog"),
    "menu": ("menu", "menu bar"),
    "slider": ("slider",),
    "spinbutton": ("spin button", "spinbutton"),
    "label": ("label", "static"),
}

WINDOW_ROLES = {"frame", "window", "dialog", "alert", "file chooser"}

STATE_NAMES: Tuple[str, ...] = (
    "ENABLED",
    "VISIBLE",
    "SHOWING",
    "SENSITIVE",
    "FOCUSED",
    "FOCUSABLE",
    "ACTIVE",
    "CHECKED",
    "SELECTED",
    "EXPANDED",
    "EDITABLE",
    "MODAL",
    "DEFAULT",
    "BUSY",
)

PREFERRED_ACTIONS: Tuple[str, ...] = ("click", "press", "activate", "toggle", "open", "select")

_ATSPI: Any = None
_ATSPI_LOCK = threading.Lock()


class AccessibilityError(RuntimeError):
    """Base error for semantic accessibility failures."""

    def __init__(self, message: str, reason: str = "accessibility_error") -> None:
        super().__init__(message)
        self.reason = reason


class AccessibilityUnavailable(AccessibilityError):
    """The accessibility bus or its typelib is not usable."""

    def __init__(self, message: str) -> None:
        super().__init__(message, reason="unavailable")


class StaleElement(AccessibilityError):
    """The referenced element no longer matches the observed UI."""


def _load_atspi() -> Any:
    """Imports and initializes Atspi lazily, caching the module."""
    global _ATSPI
    if _ATSPI is not None:
        return _ATSPI
    with _ATSPI_LOCK:
        if _ATSPI is not None:
            return _ATSPI
        try:
            import gi

            gi.require_version("Atspi", "2.0")
            from gi.repository import Atspi

            Atspi.init()
            _ATSPI = Atspi
            return Atspi
        except Exception as exc:  # pragma: no cover - depends on host packages
            raise AccessibilityUnavailable(f"AT-SPI is unavailable: {exc}") from exc


def _safe(call: Callable[[], Any], default: Any = None) -> Any:
    """Calls an accessibility getter, turning DBus errors into a default."""
    try:
        return call()
    except Exception:
        return default


def _interface_call(
    static_call: Callable[[], Any],
    proxy_call: Callable[[], Any],
    default: Any = None,
) -> Any:
    """Calls a GI interface method, falling back to the proxy method.

    gobject-introspection exposes Text/EditableText/Action/Component methods
    either as interface statics or as methods on the Accessible proxy depending
    on version. Prefer the interface form, then try the proxy form.
    """
    try:
        return static_call()
    except Exception:
        return _safe(proxy_call, default)


class AccessibilityController:
    """Semantic AT-SPI control with stale-reference protection."""

    def __init__(self, desktop_root: Any = None, guard: Any = None) -> None:
        # desktop_root is injectable for tests; production resolves lazily.
        # ``guard`` is duck-typed (``await guard.run(factory) -> outcome``) so
        # this Phase 2 module stays independent of the Phase 4 orchestrator.
        # Exactly one guard is expected process-wide; see
        # ``orchestrator/runtime.ComputerControlStack``.
        self._desktop_root = desktop_root
        self.guard = guard
        self._monitor_thread: Optional[threading.Thread] = None
        self._monitor_loop: Any = None
        self._monitor_listener: Any = None
        self._monitor_types: Tuple[str, ...] = ()

    # ------------------------------------------------------------------
    # Capability / environment
    # ------------------------------------------------------------------

    def available(self) -> bool:
        """True when the Atspi typelib and accessibility bus are usable.

        Synchronous diagnostic: performs ``_load_atspi()`` (cached after the
        first call, imports under a lock) and a ``get_desktop(0)`` D-Bus round
        trip on the calling thread. Do not call from a running event loop without
        ``asyncio.to_thread``; prefer the async controller methods for runtime
        work. Excluded from the shared guard by design (see docs).
        """
        try:
            _load_atspi()
            return self._desktop() is not None
        except AccessibilityUnavailable:
            return False
        except Exception:
            return False

    def status(self) -> Dict[str, Any]:
        """Reports backend availability and known environment pitfalls.

        Synchronous diagnostic: calls ``available()`` (which may perform a
        D-Bus round trip) and, when available, ``_list_applications()`` (a
        full application enumeration). Runtime code should use the async
        ``list_applications()`` instead; call this only from a worker thread or
        a non-async context. Excluded from the shared guard by design.
        """
        available = self.available()
        apps: List[Dict[str, Any]] = []
        error = None
        if available:
            try:
                apps = self._list_applications()
            except Exception as exc:
                error = str(exc)
        return {
            "available": available,
            "applications": apps,
            "application_count": len(apps),
            "no_at_bridge_env": os.environ.get("NO_AT_BRIDGE", "").strip().lower() not in ("", "0", "false", "no"),
            "error": error,
            "hint": (
                None
                if available
                else "Install at-spi2-core and ensure org.a11y.Bus is running "
                "(Atspi typelib from gobject-introspection)."
            ),
        }

    def _desktop(self) -> Any:
        if self._desktop_root is not None:
            return self._desktop_root
        Atspi = _load_atspi()
        return Atspi.get_desktop(0)

    async def _guarded(self, factory: Callable[[], Any]) -> Any:
        """Runs one blocking AT-SPI call through the shared guard, if any.

        Every public async method on this controller goes through here, so the
        controller is the single choke point for pyatspi/D-Bus calls: callers
        that know nothing about the guard still respect the global concurrency,
        breaker and deadline policy.

        A refused call (``busy`` / ``timeout`` / ``unavailable`` / shut down) is
        raised as :class:`AccessibilityError` with the guard status as its
        ``reason``; the public methods already turn that into
        ``{"status": "error", "reason": ...}``. An accessibility exception from
        the worker keeps its own classification (for example
        ``reason="unavailable"``), so guarded and unguarded behaviour match.
        """
        if self.guard is None:
            return await factory()
        outcome = await self.guard.run(factory)
        if outcome.ok:
            return outcome.value
        error = getattr(outcome, "error", None)
        if isinstance(error, AccessibilityError):
            raise error
        raise AccessibilityError(
            outcome.message or "The accessibility call did not complete.",
            reason=str(outcome.status or "error"),
        )

    # ------------------------------------------------------------------
    # Public async API
    # ------------------------------------------------------------------

    async def list_applications(self) -> Dict[str, Any]:
        """Lists accessible applications."""
        try:
            apps = await self._guarded(lambda: asyncio.to_thread(self._list_applications))
            return {"status": "success", "applications": apps, "count": len(apps)}
        except AccessibilityError as exc:
            return ActionResult("error", reason=exc.reason, message=str(exc)).to_dict()

    async def snapshot(
        self,
        app: Optional[str] = None,
        window: Optional[str] = None,
        max_depth: int = 6,
        max_nodes: int = 400,
        include_states: bool = True,
    ) -> Dict[str, Any]:
        """Returns an accessibility tree snapshot for an app/window."""
        try:
            return await self._guarded(
                lambda: asyncio.to_thread(
                    self._snapshot, app, window, max_depth, max_nodes, include_states
                )
            )
        except AccessibilityError as exc:
            return ActionResult("error", reason=exc.reason, message=str(exc)).to_dict()

    async def find(
        self,
        role: Optional[str] = None,
        name: Optional[str] = None,
        description: Optional[str] = None,
        app: Optional[str] = None,
        window: Optional[str] = None,
        exact: bool = False,
        limit: int = 10,
        require_action: bool = False,
    ) -> Dict[str, Any]:
        """Finds elements by role and/or accessible name.

        Returns matches ordered by name closeness, with an explicit
        ``found: false`` and ``hint`` when nothing matches so callers can fall
        back to vision instead of inventing a coordinate.
        """
        try:
            result = await self._guarded(
                lambda: asyncio.to_thread(
                    self._find, role, name, description, app, window, exact, limit,
                    require_action,
                )
            )
            if not result["matches"]:
                result["hint"] = (
                    "No accessible match. The application may not expose a full "
                    "accessibility tree; use the vision fallback (Phase 3)."
                )
            return result
        except AccessibilityError as exc:
            return ActionResult("error", reason=exc.reason, message=str(exc)).to_dict()

    async def element_info(self, ref: ElementRef | Dict[str, Any]) -> Dict[str, Any]:
        """Re-reads a referenced element's current state."""
        try:
            return await self._guarded(
                lambda: asyncio.to_thread(self._element_info, self._coerce_ref(ref))
            )
        except StaleElement as exc:
            return ActionResult("error", reason="stale_element", message=str(exc)).to_dict()
        except AccessibilityUnavailable as exc:
            return ActionResult("error", reason="unavailable", message=str(exc)).to_dict()

    async def invoke(
        self,
        ref: ElementRef | Dict[str, Any],
        action: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Invokes an accessible action (Press/Click/Activate/Toggle) on an element."""
        try:
            return await self._guarded(
                lambda: asyncio.to_thread(self._invoke, self._coerce_ref(ref), action)
            )
        except StaleElement as exc:
            return ActionResult("error", reason="stale_element", message=str(exc)).to_dict()
        except AccessibilityUnavailable as exc:
            return ActionResult("error", reason="unavailable", message=str(exc)).to_dict()

    async def set_text(self, ref: ElementRef | Dict[str, Any], text: str) -> Dict[str, Any]:
        """Replaces the contents of an accessible editable text field."""
        try:
            return await self._guarded(
                lambda: asyncio.to_thread(self._set_text, self._coerce_ref(ref), text)
            )
        except StaleElement as exc:
            return ActionResult("error", reason="stale_element", message=str(exc)).to_dict()
        except AccessibilityUnavailable as exc:
            return ActionResult("error", reason="unavailable", message=str(exc)).to_dict()

    async def get_text(self, ref: ElementRef | Dict[str, Any]) -> Dict[str, Any]:
        """Reads the text of an accessible text element."""
        try:
            return await self._guarded(
                lambda: asyncio.to_thread(self._get_text, self._coerce_ref(ref))
            )
        except StaleElement as exc:
            return ActionResult("error", reason="stale_element", message=str(exc)).to_dict()
        except AccessibilityUnavailable as exc:
            return ActionResult("error", reason="unavailable", message=str(exc)).to_dict()

    async def focus(self, ref: ElementRef | Dict[str, Any]) -> Dict[str, Any]:
        """Gives keyboard focus to an accessible element."""
        try:
            return await self._guarded(
                lambda: asyncio.to_thread(self._focus, self._coerce_ref(ref))
            )
        except StaleElement as exc:
            return ActionResult("error", reason="stale_element", message=str(exc)).to_dict()
        except AccessibilityUnavailable as exc:
            return ActionResult("error", reason="unavailable", message=str(exc)).to_dict()

    # ------------------------------------------------------------------
    # Accessible event monitoring
    # ------------------------------------------------------------------

    def start_event_monitor(
        self,
        callback: Callable[[Dict[str, Any]], None],
        event_types: Optional[Sequence[str]] = None,
    ) -> Dict[str, Any]:
        """Subscribes to accessibility events in a GLib thread.

        ``callback`` receives summarized event dictionaries and is invoked on
        the running asyncio loop. Returns a status dict; failure to start is
        reported, never raised, because events are an optimization.
        """
        if self._monitor_thread is not None and self._monitor_thread.is_alive():
            return {"status": "success", "already_running": True}

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return {"status": "error", "reason": "no_event_loop"}

        types = tuple(
            event_types
            or (
                "object:state-changed:focused",
                "object:state-changed:active",
                "object:state-changed:checked",
                "window:activate",
                "window:deactivate",
                "object:property-change:accessible-name",
            )
        )
        self._monitor_types = types

        def runner() -> None:
            try:
                Atspi = _load_atspi()
                from gi.repository import GLib

                def on_event(event: Any) -> None:
                    try:
                        payload = self._summarize_event(event)
                        loop.call_soon_threadsafe(callback, payload)
                    except Exception:
                        pass

                self._monitor_listener = Atspi.EventListener.new(on_event)
                for event_type in types:
                    self._monitor_listener.register(event_type)
                self._monitor_loop = GLib.MainLoop()
                self._monitor_loop.run()
            except Exception as exc:  # pragma: no cover - host dependent
                logger.warning("accessibility_event_monitor_error error=%s", exc)
            finally:
                self._monitor_listener = None
                self._monitor_loop = None

        self._monitor_thread = threading.Thread(
            target=runner, name="astra-atspi-events", daemon=True
        )
        self._monitor_thread.start()
        return {"status": "success", "event_types": list(types)}

    def stop_event_monitor(self) -> Dict[str, Any]:
        """Stops the accessibility event listener thread, if any.

        Thread safety: scheduling ``loop.quit`` on the GLib main loop is the
        only cross-thread action; the thread itself is then joined with a short
        bounded timeout so shutdown cannot hang on a wedged listener, while a
        still-alive thread is left as a daemon (it will exit with the process).
        The monitor never acquires an AT-SPI guard slot, so it cannot starve
        guarded operations.
        """
        loop = self._monitor_loop
        if loop is not None:
            try:
                from gi.repository import GLib

                GLib.idle_add(loop.quit)
            except Exception:
                pass
        thread = self._monitor_thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=1.0)
        self._monitor_thread = None
        self._monitor_loop = None
        self._monitor_listener = None
        return {"status": "success"}

    # ------------------------------------------------------------------
    # Synchronous internals (run in a worker thread)
    # ------------------------------------------------------------------

    @staticmethod
    def _coerce_ref(ref: ElementRef | Dict[str, Any]) -> ElementRef:
        return ref if isinstance(ref, ElementRef) else ElementRef.from_dict(ref)

    def _list_applications(self) -> List[Dict[str, Any]]:
        desktop = self._desktop()
        apps: List[Dict[str, Any]] = []
        for index, node in enumerate(self._children(desktop)):
            apps.append(
                {
                    "index": index,
                    "name": _safe(node.get_name, "") or "",
                    "role": _safe(node.get_role_name, "") or "",
                    "pid": _safe(node.get_process_id),
                    "children": _safe(node.get_child_count, 0) or 0,
                }
            )
        return apps

    def _children(self, node: Any) -> List[Any]:
        count = _safe(node.get_child_count, 0) or 0
        children: List[Any] = []
        for index in range(max(0, count)):
            child = _safe(lambda i=index: node.get_child_at_index(i))
            if child is not None:
                children.append(child)
        return children

    def _find_app_node(self, app: Optional[str]) -> Tuple[Any, str, Optional[int]]:
        desktop = self._desktop()
        entries: List[Tuple[Any, str, Optional[int]]] = []
        for node in self._children(desktop):
            name = _safe(node.get_name, "") or ""
            entries.append((node, name, _safe(node.get_process_id)))
        if not entries:
            raise AccessibilityError(
                "No accessible applications are running.", reason="no_applications"
            )

        if app:
            needle = app.lower().strip()
            for node, name, pid in entries:
                if name.lower() == needle or (pid is not None and str(pid) == needle):
                    return node, name, pid
            for node, name, pid in entries:
                if needle in name.lower():
                    return node, name, pid
            raise AccessibilityError(
                f"Application '{app}' is not accessible. Available: "
                + ", ".join(name for _, name, _ in entries),
                reason="app_not_found",
            )

        # No app given: prefer the app that owns an ACTIVE window.
        for node, name, pid in entries:
            for child in self._children(node):
                if self._state(child, "ACTIVE"):
                    return node, name, pid
        return entries[0][0], entries[0][1], entries[0][2]

    def _state(self, node: Any, state_name: str) -> bool:
        try:
            Atspi = _load_atspi()
            state_set = node.get_state_set()
            state_type = getattr(Atspi.StateType, state_name, None)
            return bool(state_type is not None and state_set.contains(state_type))
        except Exception:
            return False

    def _states(self, node: Any) -> Dict[str, bool]:
        return {name.lower(): self._state(node, name) for name in STATE_NAMES}

    def _action_names(self, node: Any) -> List[str]:
        iface = _safe(node.get_action_iface)
        if iface is None:
            return []
        Atspi = _load_atspi()
        count = _interface_call(
            lambda: Atspi.Action.get_n_actions(iface), iface.get_n_actions, 0
        ) or 0
        names: List[str] = []
        for index in range(max(0, count)):
            name = _interface_call(
                lambda i=index: Atspi.Action.get_action_name(iface, i),
                lambda i=index: iface.get_action_name(i),
            )
            if name:
                names.append(name)
        return names

    def _bounds(self, node: Any) -> Optional[Dict[str, int]]:
        try:
            from gi.repository import Atspi

            ok, x, y, width, height = node.get_extents(Atspi.CoordType.SCREEN)
            if ok and width > 0 and height > 0:
                return {"x": int(x), "y": int(y), "width": int(width), "height": int(height)}
        except Exception:
            return None
        return None

    def _info(self, node: Any, app: str, pid: Optional[int], path: Tuple[int, ...]) -> Dict[str, Any]:
        role = _safe(node.get_role_name, "") or "unknown"
        name = _safe(node.get_name, "") or ""
        description = _safe(node.get_description, "") or ""
        return {
            "app": app,
            "pid": pid,
            "path": list(path),
            "role": role,
            "name": name,
            "description": description,
            "states": self._states(node),
            "actions": self._action_names(node),
            "bounds": self._bounds(node),
            "has_children": (_safe(node.get_child_count, 0) or 0) > 0,
            "ref": {"app": app, "pid": pid, "path": list(path), "role": role, "name": name},
        }

    def _window_roots(self, app_node: Any) -> List[Tuple[Tuple[int, ...], Any, str]]:
        roots: List[Tuple[Tuple[int, ...], Any, str]] = []
        for index, child in enumerate(self._children(app_node)):
            role = (_safe(child.get_role_name, "") or "").lower()
            if role in WINDOW_ROLES:
                roots.append(((index,), child, _safe(child.get_name, "") or ""))
        return roots

    def _snapshot(
        self,
        app: Optional[str],
        window: Optional[str],
        max_depth: int,
        max_nodes: int,
        include_states: bool,
    ) -> Dict[str, Any]:
        app_node, app_name, pid = self._find_app_node(app)
        max_depth = max(1, min(12, int(max_depth)))
        max_nodes = max(1, min(2000, int(max_nodes)))

        roots: List[Tuple[Tuple[int, ...], Any]] = []
        if window:
            needle = window.lower().strip()
            matches = [
                (path, node, title)
                for path, node, title in self._window_roots(app_node)
                if needle in title.lower()
            ]
            if not matches:
                return ActionResult(
                    "error",
                    reason="window_not_found",
                    message=f"No accessible window matching '{window}' in {app_name}.",
                ).to_dict()
            path, node, _ = matches[0]
            roots.append((path, node))
        else:
            roots = [(path, node) for path, node, _ in self._window_roots(app_node)]
            if not roots:
                roots = [((), app_node)]

        nodes: List[Dict[str, Any]] = []
        truncated = False
        stack: List[Tuple[Any, Tuple[int, ...], int]] = [
            (node, base_path, 1) for base_path, node in reversed(roots)
        ]
        while stack:
            node, path, depth = stack.pop()
            if len(nodes) >= max_nodes:
                truncated = True
                break
            info = self._info(node, app_name, pid, path)
            if not include_states:
                info.pop("states", None)
            nodes.append(info)
            child_count = _safe(node.get_child_count, 0) or 0
            if depth >= max_depth:
                if child_count > 0:
                    truncated = True
                continue
            if child_count <= 0:
                continue
            children = self._children(node)
            for index in range(len(children) - 1, -1, -1):
                stack.append((children[index], path + (index,), depth + 1))

        return {
            "status": "success",
            "app": app_name,
            "pid": pid,
            "window": window,
            "nodes": nodes,
            "count": len(nodes),
            "truncated": truncated,
            "has_actions": any(node["actions"] for node in nodes),
            "windows": [
                {"path": list(path), "title": title}
                for path, _, title in self._window_roots(app_node)
            ],
        }

    def _role_matches(self, wanted: str, actual: str) -> bool:
        wanted = wanted.lower().strip()
        actual = actual.lower().strip()
        candidates = ROLE_ALIASES.get(wanted, (wanted,))
        return any(candidate == actual or candidate in actual for candidate in candidates)

    def _find(
        self,
        role: Optional[str],
        name: Optional[str],
        description: Optional[str],
        app: Optional[str],
        window: Optional[str],
        exact: bool,
        limit: int,
        require_action: bool,
    ) -> Dict[str, Any]:
        snap = self._snapshot(app, window, max_depth=10, max_nodes=2000, include_states=True)
        if snap.get("status") != "success":
            return snap

        needle = name.lower().strip() if name else None
        desc_needle = description.lower().strip() if description else None
        matches: List[Tuple[Tuple[int, int, int], Dict[str, Any]]] = []

        for node in snap["nodes"]:
            if role and not self._role_matches(role, node["role"]):
                continue
            if require_action and not node["actions"]:
                continue
            node_name = (node.get("name") or "").lower()
            node_desc = (node.get("description") or "").lower()

            if needle:
                if exact:
                    if node_name != needle:
                        continue
                    score = 0
                elif node_name == needle:
                    score = 0
                elif node_name.startswith(needle):
                    score = 1
                elif needle in node_name:
                    score = 2
                else:
                    continue
            else:
                score = 3

            if desc_needle:
                if exact:
                    if node_desc != desc_needle:
                        continue
                elif desc_needle not in node_desc:
                    continue
                score += 1

            # Prefer actionable, enabled, focused elements when otherwise tied.
            tiebreak = 0 if node["actions"] else 1
            if node["states"].get("focused"):
                tiebreak -= 1
            matches.append(((score, tiebreak, len(node_name)), node))

        matches.sort(key=lambda item: item[0])
        selected = [node for _, node in matches[: max(1, min(50, int(limit)))]]
        return {
            "status": "success",
            "app": snap["app"],
            "window": window,
            "matches": selected,
            "found": bool(selected),
            "truncated": snap["truncated"],
        }

    def _resolve(self, ref: ElementRef) -> Any:
        app_node, app_name, pid = self._find_app_node(ref.app)
        node = app_node
        for index in ref.path:
            children = self._children(node)
            if index < 0 or index >= len(children):
                raise StaleElement(
                    f"Element path {list(ref.path)} no longer exists in {app_name}."
                )
            node = children[index]

        role = (_safe(node.get_role_name, "") or "").lower()
        name = _safe(node.get_name, "") or ""
        if ref.role and role != ref.role.lower():
            raise StaleElement(
                f"Element at {list(ref.path)} is now role '{role}', expected '{ref.role}'."
            )
        if ref.name and name != ref.name:
            raise StaleElement(
                f"Element at {list(ref.path)} is now named '{name}', expected '{ref.name}'."
            )
        return node

    def _element_info(self, ref: ElementRef) -> Dict[str, Any]:
        node = self._resolve(ref)
        info = self._info(node, ref.app, ref.pid, ref.path)
        return {"status": "success", "element": info}

    def _invoke(self, ref: ElementRef, action: Optional[str]) -> Dict[str, Any]:
        node = self._resolve(ref)
        iface = _safe(node.get_action_iface)
        if iface is None:
            return ActionResult(
                "error", reason="no_actions", message="Element exposes no accessible actions."
            ).to_dict()

        names = self._action_names(node)
        if not names:
            return ActionResult(
                "error", reason="no_actions", message="Element exposes no accessible actions."
            ).to_dict()

        chosen: Optional[str] = None
        if action:
            wanted = action.lower().strip()
            for candidate in names:
                if candidate.lower() == wanted:
                    chosen = candidate
                    break
            if chosen is None:
                for candidate in names:
                    if wanted in candidate.lower():
                        chosen = candidate
                        break
        else:
            for preferred in PREFERRED_ACTIONS:
                for candidate in names:
                    if candidate.lower() == preferred:
                        chosen = candidate
                        break
                if chosen:
                    break
            chosen = chosen or names[0]

        if chosen is None:
            return ActionResult(
                "error",
                reason="action_not_found",
                message=f"Action '{action}' is not available. Available: {names}",
            ).to_dict()

        index = names.index(chosen)
        Atspi = _load_atspi()
        ok = bool(
            _interface_call(
                lambda: Atspi.Action.do_action(iface, index),
                lambda: iface.do_action(index),
                False,
            )
        )
        info = self._info(node, ref.app, ref.pid, ref.path)
        logger.info(
            "accessibility_action %s",
            json.dumps(
                {"action": chosen, "role": info["role"], "name": info["name"], "ok": ok},
                default=str,
            ),
        )
        if not ok:
            return ActionResult(
                "error", reason="action_failed", message=f"'{chosen}' was rejected.", element=info
            ).to_dict()
        return ActionResult(
            "success",
            message=f"Invoked '{chosen}' on {info['role']} '{info['name']}'.",
            element=info,
            detail={"action": chosen, "available_actions": names},
        ).to_dict()

    def _set_text(self, ref: ElementRef, text: str) -> Dict[str, Any]:
        node = self._resolve(ref)
        iface = _safe(node.get_editable_text_iface)
        if iface is None:
            return ActionResult(
                "error", reason="not_editable", message="Element is not an editable text field."
            ).to_dict()
        Atspi = _load_atspi()
        try:
            # Use the interface method explicitly: the Accessible proxy may
            # shadow Text/EditableText methods with deprecated no-arg versions.
            ok = _interface_call(
                lambda: Atspi.EditableText.set_text_contents(iface, text),
                lambda: iface.set_text_contents(text),
            )
        except Exception as exc:
            return ActionResult("error", reason="set_text_failed", message=str(exc)).to_dict()
        if ok is False:
            return ActionResult("error", reason="set_text_failed", message="Text was rejected.").to_dict()

        actual = self._read_text(node)
        verified = (actual == text) if actual is not None else None
        info = self._info(node, ref.app, ref.pid, ref.path)
        logger.info(
            "accessibility_set_text %s",
            json.dumps(
                {"role": info["role"], "name": info["name"], "length": len(text), "verified": verified}
            ),
        )
        return ActionResult(
            "success",
            message=f"Set text on {info['role']} '{info['name']}'.",
            element=info,
            detail={
                "text": actual if actual is not None else text,
                "verified": verified,
            },
        ).to_dict()

    def _get_text(self, ref: ElementRef) -> Dict[str, Any]:
        node = self._resolve(ref)
        text = self._read_text(node)
        if text is None:
            return ActionResult(
                "error", reason="no_text", message="Element exposes no text interface."
            ).to_dict()
        return ActionResult(
            "success",
            message=f"Read {len(text)} character(s).",
            element=self._info(node, ref.app, ref.pid, ref.path),
            detail={"text": text},
        ).to_dict()

    def _read_text(self, node: Any) -> Optional[str]:
        text_iface = _safe(node.get_text_iface)
        if text_iface is None:
            return None
        Atspi = _load_atspi()
        # Atspi.Text.get_text(accessible, start, end); calling the proxy's
        # get_text() hits the deprecated Accessible version and raises.
        return _interface_call(
            lambda: Atspi.Text.get_text(text_iface, 0, -1),
            lambda: text_iface.get_text(0, -1),
        )

    def _focus(self, ref: ElementRef) -> Dict[str, Any]:
        node = self._resolve(ref)
        component = _safe(node.get_component_iface)
        ok = False
        if component is not None:
            Atspi = _load_atspi()
            ok = bool(
                _interface_call(
                    lambda: Atspi.Component.grab_focus(component),
                    component.grab_focus,
                    False,
                )
            )
        if not ok:
            ok = bool(_safe(node.grab_focus, False))
        info = self._info(node, ref.app, ref.pid, ref.path)
        if ok:
            return ActionResult(
                "success",
                message=f"Focused {info['role']} '{info['name']}'.",
                element=info,
            ).to_dict()
        return ActionResult(
            "error", reason="focus_failed", message="The element refused focus.", element=info
        ).to_dict()

    def _summarize_event(self, event: Any) -> Dict[str, Any]:
        source = _safe(lambda: event.source)
        return {
            "type": _safe(lambda: event.type, ""),
            "detail1": _safe(lambda: event.detail1, ""),
            "detail2": _safe(lambda: event.detail2, ""),
            "app": _safe(lambda: source.get_application().get_name(), "") if source else "",
            "name": _safe(lambda: source.get_name(), "") if source else "",
            "role": _safe(lambda: source.get_role_name(), "") if source else "",
        }
