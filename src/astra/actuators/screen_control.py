"""
Screen Control Actuator for Astra 2.0.

Gives Astra real hands on the desktop instead of read-only observation:
- Absolute and relative cursor movement through the Hyprland Lua dispatcher
  (`hl.dsp.cursor.move`) with a ydotool fallback.
- Mouse clicks, wheel scrolling, and drag gestures through ydotool (/dev/uinput).
- Text entry and keyboard shortcuts through wtype.

Every action runs asynchronously so the event loop never blocks on the compositor.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import time
from typing import Any, Dict, List, Optional

from astra.actuators.base import BaseActuator

logger = logging.getLogger("astra.actuators.screen_control")

YDOTOOLD_HINT = (
    "ydotool cannot reach its daemon (needed for mouse buttons and key down/up). "
    "Create the uinput-backed daemon once: add your user to the 'input' group, "
    "then log out and back in, and run "
    "`ydotoold --socket-path $XDG_RUNTIME_DIR/.ydotool_socket` (a systemd user "
    "unit works too). Keyboard typing and pointer movement keep working without it."
)

# ydotool click button codes: 0x00 LEFT, 0x01 RIGHT, 0x02 MIDDLE, ...
BUTTON_CODES: Dict[str, int] = {
    "left": 0x00,
    "right": 0x01,
    "middle": 0x02,
    "side": 0x03,
    "back": 0x06,
    "forward": 0x05,
}

# Linux evdev key codes for ydotool key down/up (KEY_* in input-event-codes.h).
KEY_CODES: Dict[str, int] = {
    "esc": 1, "escape": 1,
    "1": 2, "2": 3, "3": 4, "4": 5, "5": 6,
    "6": 7, "7": 8, "8": 9, "9": 10, "0": 11,
    "minus": 12, "equal": 13, "backspace": 14, "tab": 15,
    "q": 16, "w": 17, "e": 18, "r": 19, "t": 20, "y": 21, "u": 22, "i": 23, "o": 24, "p": 25,
    "leftbrace": 26, "rightbrace": 27, "enter": 28, "return": 28,
    "ctrl": 29, "leftctrl": 29,
    "a": 30, "s": 31, "d": 32, "f": 33, "g": 34, "h": 35, "j": 36, "k": 37, "l": 38,
    "semicolon": 39, "apostrophe": 40, "grave": 41,
    "shift": 42, "leftshift": 42, "backslash": 43,
    "z": 44, "x": 45, "c": 46, "v": 47, "b": 48, "n": 49, "m": 50,
    "comma": 51, "dot": 52, "period": 52, "slash": 53,
    "alt": 56, "leftalt": 56, "space": 57, "capslock": 58,
    "f1": 59, "f2": 60, "f3": 61, "f4": 62, "f5": 63,
    "f6": 64, "f7": 65, "f8": 66, "f9": 67, "f10": 68,
    "f11": 87, "f12": 88,
    "home": 102, "up": 103, "pageup": 104, "prior": 104,
    "left": 105, "right": 106, "end": 107,
    "down": 108, "pagedown": 109, "next": 109,
    "insert": 110, "delete": 111, "del": 111,
    "super": 125, "meta": 125, "logo": 125,
}
BUTTON_DOWN = 0x40
BUTTON_UP = 0x80

MODIFIER_NAMES: Dict[str, str] = {
    "ctrl": "ctrl",
    "control": "ctrl",
    "shift": "shift",
    "alt": "alt",
    "super": "logo",
    "meta": "logo",
    "win": "logo",
    "logo": "logo",
}

KEYSYM_NAMES: Dict[str, str] = {
    "enter": "Return",
    "return": "Return",
    "esc": "Escape",
    "escape": "Escape",
    "tab": "Tab",
    "space": "space",
    "backspace": "BackSpace",
    "delete": "Delete",
    "del": "Delete",
    "up": "Up",
    "down": "Down",
    "left": "Left",
    "right": "Right",
    "pageup": "Prior",
    "page_up": "Prior",
    "pagedown": "Next",
    "page_down": "Next",
    "home": "Home",
    "end": "End",
}


class ScreenControlActuator(BaseActuator):
    """
    Actuator for real pointer and keyboard control on the user's Wayland desktop.
    """

    name: str = "screen_control"

    ALLOWED_ACTIONS = {
        "capabilities",
        "move_cursor",
        "move_cursor_relative",
        "get_cursor",
        "click",
        "mouse_down",
        "mouse_up",
        "scroll",
        "drag",
        "type_text",
        "key",
        "key_down",
        "key_up",
    }

    def __init__(
        self,
        hyprctl_bin: Optional[str] = None,
        ydotool_bin: Optional[str] = None,
        wtype_bin: Optional[str] = None,
    ) -> None:
        self.hyprctl_bin = hyprctl_bin or shutil.which("hyprctl")
        self.ydotool_bin = ydotool_bin or shutil.which("ydotool")
        self.wtype_bin = wtype_bin or shutil.which("wtype")

    @property
    def is_hyprland(self) -> bool:
        """True when the Hyprland IPC socket is reachable."""
        return bool(self.hyprctl_bin and os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"))

    # --------------------------------------------------------------------------
    # Process helpers
    # --------------------------------------------------------------------------

    async def _run(self, cmd: List[str], timeout: float = 5.0) -> Dict[str, Any]:
        """Runs a command asynchronously and returns its exit code and output."""
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
            return {
                "code": proc.returncode or 0,
                "out": stdout.decode("utf-8", errors="replace").strip(),
                "err": stderr.decode("utf-8", errors="replace").strip(),
            }
        except asyncio.TimeoutError:
            return {"code": -1, "out": "", "err": f"Command timed out after {timeout}s"}
        except Exception as e:
            return {"code": -1, "out": "", "err": str(e)}

    @staticmethod
    def _ydotool_socket() -> str:
        return os.environ.get("YDOTOOL_SOCKET") or os.path.join(
            os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"), ".ydotool_socket"
        )

    async def _ydotool(self, args: List[str], timeout: float = 5.0) -> Dict[str, Any]:
        """Runs a ydotool command, converting a missing daemon into a clear hint."""
        if not self.ydotool_bin:
            return {"code": -1, "out": "", "err": "ydotool is not installed."}
        if not os.path.exists(self._ydotool_socket()):
            return {"code": -1, "out": "", "err": YDOTOOLD_HINT}

        res = await self._run([self.ydotool_bin, *args], timeout=timeout)
        combined = f"{res.get('err') or ''} {res.get('out') or ''}".lower()
        if res["code"] != 0:
            if "ydotoold" in combined or "failed to connect socket" in combined:
                return {"code": -1, "out": res.get("out", ""), "err": YDOTOOLD_HINT}
        return res

    @staticmethod
    def _to_int(value: Any, default: int = 0) -> int:
        """Coerces a value to an integer, falling back to default."""
        try:
            return int(float(str(value).strip()))
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _click_code(button: str) -> int:
        """Returns the ydotool click code (down+up) for a button name."""
        return 0xC0 | BUTTON_CODES.get(button.lower().strip(), 0x00)

    # --------------------------------------------------------------------------
    # Actions
    # --------------------------------------------------------------------------

    async def execute(self, tool_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Dispatches a screen control action."""
        action = str(arguments.get("action") or "").lower().strip()
        if action not in self.ALLOWED_ACTIONS:
            return {
                "status": "error",
                "message": f"Unknown screen action '{action}'. Supported: {sorted(self.ALLOWED_ACTIONS)}",
            }

        logger.info("Executing screen control action '%s' with %s", action, arguments)

        try:
            if action == "capabilities":
                return {"status": "success", **self.capabilities()}

            if action == "get_cursor":
                return await self.get_cursor_position()

            if action == "move_cursor":
                return await self.move_cursor(
                    self._to_int(arguments.get("x")),
                    self._to_int(arguments.get("y")),
                )

            if action == "move_cursor_relative":
                return await self.move_cursor_relative(
                    self._to_int(arguments.get("dx")),
                    self._to_int(arguments.get("dy")),
                )

            if action == "click":
                x = arguments.get("x")
                y = arguments.get("y")
                return await self.click(
                    x=None if x is None else self._to_int(x),
                    y=None if y is None else self._to_int(y),
                    button=str(arguments.get("button") or "left"),
                    double=bool(arguments.get("double") or False),
                )

            if action in ("mouse_down", "mouse_up"):
                x = arguments.get("x")
                y = arguments.get("y")
                return await (
                    self.mouse_down if action == "mouse_down" else self.mouse_up
                )(
                    button=str(arguments.get("button") or "left"),
                    x=None if x is None else self._to_int(x),
                    y=None if y is None else self._to_int(y),
                )

            if action == "scroll":
                return await self.scroll(
                    direction=str(arguments.get("direction") or "down"),
                    amount=max(1, self._to_int(arguments.get("amount"), 3)),
                )

            if action == "drag":
                return await self.drag(
                    self._to_int(arguments.get("x")),
                    self._to_int(arguments.get("y")),
                    self._to_int(arguments.get("to_x")),
                    self._to_int(arguments.get("to_y")),
                    button=str(arguments.get("button") or "left"),
                    steps=max(2, min(60, self._to_int(arguments.get("steps"), 12))),
                )

            if action == "type_text":
                return await self.type_text(
                    str(arguments.get("text") or ""),
                    delay_ms=max(1, min(60, self._to_int(arguments.get("delay_ms"), 8))),
                )

            if action == "key":
                return await self.send_keys(
                    str(arguments.get("keys") or ""),
                    repeat=max(1, min(20, self._to_int(arguments.get("repeat"), 1))),
                )

            if action in ("key_down", "key_up"):
                key = str(arguments.get("key") or arguments.get("keys") or "")
                return await (
                    self.key_down if action == "key_down" else self.key_up
                )(key)

            return {"status": "error", "message": f"Unhandled screen action '{action}'."}
        except Exception as e:
            logger.error("ScreenControlActuator execution error: %s", e)
            return {"status": "error", "message": f"Screen control failed: {e}"}
        finally:
            logger.info(
                "input_event %s",
                json.dumps(
                    {
                        "action": action,
                        "parameters": {
                            k: v
                            for k, v in arguments.items()
                            if k in {"x", "y", "dx", "dy", "to_x", "to_y", "button",
                                     "double", "direction", "amount", "keys", "key", "steps"}
                        },
                    },
                    default=str,
                ),
            )

    async def get_cursor_position(self) -> Dict[str, Any]:
        """Returns the current absolute cursor position."""
        if self.is_hyprland:
            res = await self._run([self.hyprctl_bin, "-j", "cursorpos"])
            if res["code"] == 0 and res["out"].lstrip().startswith("{"):
                try:
                    data = json.loads(res["out"])
                    x, y = int(data["x"]), int(data["y"])
                    return {
                        "status": "success",
                        "x": x,
                        "y": y,
                        "summary": f"Cursor is at ({x}, {y}).",
                    }
                except (ValueError, KeyError, TypeError):
                    pass
            res = await self._run([self.hyprctl_bin, "cursorpos"])
            if res["code"] == 0 and "," in res["out"]:
                try:
                    x_str, y_str = res["out"].replace(" ", "").split(",", 1)
                    return {
                        "status": "success",
                        "x": int(float(x_str)),
                        "y": int(float(y_str)),
                        "summary": f"Cursor is at ({int(float(x_str))}, {int(float(y_str))}).",
                    }
                except ValueError:
                    pass
        return {"status": "error", "message": "Could not read the cursor position from Hyprland."}

    async def move_cursor(self, x: int, y: int) -> Dict[str, Any]:
        """Moves the cursor to absolute screen coordinates (x, y)."""
        if self.is_hyprland:
            # Hyprland 0.57+ exposes a Lua dispatcher; bare hl.dsp.* only
            # constructs (and prints) a dispatcher, so it must be wrapped.
            res = await self._run(
                [
                    self.hyprctl_bin,
                    "repl",
                    f"hl.dispatch(hl.dsp.cursor.move({{x={x}, y={y}}}))",
                ]
            )
            combined = f"{res['out']} {res['err']}".lower()
            dispatched = res["code"] == 0 and "error" not in combined
            if dispatched:
                position = await self.get_cursor_position()
                if position.get("status") == "success":
                    if abs(position["x"] - x) <= 2 and abs(position["y"] - y) <= 2:
                        return {
                            "status": "success",
                            "x": x,
                            "y": y,
                            "backend": "hyprland",
                            "summary": f"Cursor moved to ({x}, {y}).",
                        }
                    logger.warning(
                        "Hyprland reported a move to (%s, %s) but the cursor is at (%s, %s)",
                        x, y, position.get("x"), position.get("y"),
                    )
                else:
                    return {
                        "status": "success",
                        "x": x,
                        "y": y,
                        "backend": "hyprland",
                        "summary": f"Cursor moved to ({x}, {y}).",
                    }
            else:
                logger.debug("Hyprland cursor move failed, trying ydotool: %s", res["err"])

        res = await self._ydotool(["mousemove", "--absolute", str(x), str(y)])
        if res["code"] == 0:
            return {
                "status": "success",
                "x": x,
                "y": y,
                "backend": "ydotool",
                "summary": f"Cursor moved to ({x}, {y}).",
            }
        return {"status": "error", "message": res["err"] or "Cursor move failed."}

    async def move_cursor_relative(self, dx: int, dy: int) -> Dict[str, Any]:
        """Moves the cursor relative to its current position."""
        position = await self.get_cursor_position()
        if position.get("status") != "success":
            # Fall back to ydotool relative movement when the position is unknown.
            res = await self._ydotool(["mousemove", "-x", str(dx), "-y", str(dy)])
            if res["code"] == 0:
                return {
                    "status": "success",
                    "dx": dx,
                    "dy": dy,
                    "backend": "ydotool",
                    "summary": f"Cursor moved by ({dx}, {dy}).",
                }
            return {"status": "error", "message": res["err"] or "Relative cursor move failed."}

        return await self.move_cursor(position["x"] + dx, position["y"] + dy)

    async def click(
        self,
        x: Optional[int] = None,
        y: Optional[int] = None,
        button: str = "left",
        double: bool = False,
    ) -> Dict[str, Any]:
        """Clicks a mouse button, optionally after moving to (x, y)."""
        if x is not None or y is not None:
            if x is None or y is None:
                return {"status": "error", "message": "Both x and y are required to click at a position."}
            moved = await self.move_cursor(x, y)
            if moved.get("status") != "success":
                return moved

        button_name = button.lower().strip()
        if button_name not in BUTTON_CODES:
            return {"status": "error", "message": f"Unknown button '{button}'. Use left, right, or middle."}

        res = await self._ydotool(
            ["click", "-r", "2" if double else "1", hex(self._click_code(button_name))]
        )
        if res["code"] == 0:
            label = "Double-clicked" if double else "Clicked"
            location = f" at ({x}, {y})" if x is not None and y is not None else ""
            return {
                "status": "success",
                "button": button_name,
                "double": double,
                "x": x,
                "y": y,
                "summary": f"{label} {button_name} mouse button{location}.",
            }
        return {"status": "error", "message": res["err"] or "Mouse click failed."}

    async def scroll(self, direction: str = "down", amount: int = 3) -> Dict[str, Any]:
        """Scrolls the mouse wheel in a direction by a number of steps."""
        direction_name = direction.lower().strip()
        if direction_name not in ("up", "down", "left", "right"):
            return {"status": "error", "message": f"Unknown scroll direction '{direction}'."}

        horizontal = -amount if direction_name == "left" else (amount if direction_name == "right" else 0)
        vertical = -amount if direction_name == "up" else (amount if direction_name == "down" else 0)

        # 1. Preferred: native ydotool wheel support (ydotool 1.x takes two
        #    positional values; older builds used -x/-y).
        for wheel_args in (
            ["mousemove", "--wheel", str(horizontal), str(vertical)],
            ["mousemove", "--wheel", "-x", str(horizontal), "-y", str(vertical)],
            ["mousemove", "-w", "-x", str(horizontal), "-y", str(vertical)],
        ):
            res = await self._ydotool(wheel_args)
            if res["code"] == 0:
                return {
                    "status": "success",
                    "direction": direction_name,
                    "amount": amount,
                    "backend": "ydotool",
                    "summary": f"Scrolled {direction_name} by {amount} step(s).",
                }

        # 2. Fallback: keyboard scrolling when the wheel is unavailable
        keysym = {
            "up": "Prior",
            "down": "Next",
            "left": "Left",
            "right": "Right",
        }[direction_name]
        result = await self.send_keys(keysym, repeat=amount)
        if result.get("status") == "success":
            result["backend"] = "keyboard"
            result["summary"] = (
                f"Scrolled {direction_name} by {amount} step(s) with the keyboard."
            )
        return result

    async def type_text(self, text: str, delay_ms: int = 8) -> Dict[str, Any]:
        """Types Unicode text into the focused application via wtype."""
        if not text:
            return {"status": "error", "message": "Text to type cannot be empty."}
        if not self.wtype_bin:
            return {"status": "error", "message": "wtype is not installed; cannot type text."}

        # wtype sends one virtual-keyboard transaction per call; keep argument
        # sizes sane for long text while preserving order and spacing.
        chunk_size = 1000
        chunks = [text[i:i + chunk_size] for i in range(0, len(text), chunk_size)]
        for index, chunk in enumerate(chunks):
            res = await self._run(
                [self.wtype_bin, "-d", str(delay_ms), chunk],
                timeout=max(30.0, 5.0 * len(chunk) / 100),
            )
            if res["code"] != 0:
                return {
                    "status": "error",
                    "message": res["err"] or f"Typing failed at chunk {index + 1}/{len(chunks)}.",
                    "typed_characters": index * chunk_size,
                }
        return {
            "status": "success",
            "typed_characters": len(text),
            "backend": "wtype",
            "summary": f"Typed {len(text)} character(s) into the focused window.",
        }

    async def send_keys(self, keys: str, repeat: int = 1) -> Dict[str, Any]:
        """Sends a keyboard shortcut such as 'ctrl+l' or 'super+Return'."""
        combo = (keys or "").strip()
        if not combo:
            return {"status": "error", "message": "Keyboard shortcut is required, e.g. 'ctrl+l'."}
        if not self.wtype_bin:
            return {"status": "error", "message": "wtype is not installed; cannot send keys."}

        parts = [part.strip() for part in combo.split("+") if part.strip()]
        if not parts:
            return {"status": "error", "message": f"Could not parse shortcut '{keys}'."}

        modifiers: List[str] = []
        for part in parts[:-1]:
            mapped = MODIFIER_NAMES.get(part.lower())
            if not mapped:
                return {
                    "status": "error",
                    "message": f"Unknown modifier '{part}'. Use ctrl, shift, alt, or super.",
                }
            modifiers.append(mapped)

        key_name = KEYSYM_NAMES.get(parts[-1].lower(), parts[-1])

        cmd: List[str] = [self.wtype_bin]
        for modifier in modifiers:
            cmd.extend(["-M", modifier])
        for _ in range(max(1, repeat)):
            cmd.extend(["-k", key_name])
        for modifier in reversed(modifiers):
            cmd.extend(["-m", modifier])

        res = await self._run(cmd)
        if res["code"] == 0:
            return {
                "status": "success",
                "keys": combo,
                "repeat": max(1, repeat),
                "summary": f"Sent keyboard shortcut '{combo}'.",
            }
        return {"status": "error", "message": res["err"] or f"Could not send shortcut '{combo}'."}

    async def drag(
        self,
        x: int,
        y: int,
        to_x: int,
        to_y: int,
        button: str = "left",
        steps: int = 12,
    ) -> Dict[str, Any]:
        """Presses a mouse button at (x, y), moves smoothly to (to_x, to_y), then releases it."""
        button_name = button.lower().strip()
        if button_name not in BUTTON_CODES:
            return {
                "status": "error",
                "message": f"Unknown button '{button}'. Use left, right, or middle.",
            }

        moved = await self.move_cursor(x, y)
        if moved.get("status") != "success":
            return moved

        button_code = BUTTON_CODES[button_name]
        pressed = await self._ydotool(["click", hex(BUTTON_DOWN | button_code)])
        if pressed["code"] != 0:
            return {"status": "error", "message": pressed["err"] or "Could not press the mouse button."}

        release_code = BUTTON_UP | button_code
        steps = max(2, min(60, int(steps)))
        dragged: Dict[str, Any] = {"status": "success"}
        try:
            for step in range(1, steps + 1):
                ix = round(x + (to_x - x) * step / steps)
                iy = round(y + (to_y - y) * step / steps)
                dragged = await self.move_cursor(ix, iy)
                if dragged.get("status") != "success":
                    break
                await asyncio.sleep(0.016)
        finally:
            released = await self._ydotool(["click", hex(release_code)])
            if released["code"] != 0:
                # Retry the release once so a drag never leaves the button held down.
                released = await self._ydotool(["click", hex(release_code)])

        if dragged.get("status") != "success":
            return dragged
        if released["code"] != 0:
            return {
                "status": "error",
                "message": released["err"] or "Drag moved but the button could not be released.",
            }

        return {
            "status": "success",
            "from": {"x": x, "y": y},
            "to": {"x": to_x, "y": to_y},
            "steps": steps,
            "summary": f"Dragged {button_name} button from ({x}, {y}) to ({to_x}, {to_y}).",
        }

    # --------------------------------------------------------------------------
    # Backends, button hold, and key hold
    # --------------------------------------------------------------------------

    def capabilities(self) -> Dict[str, Any]:
        """Reports which Wayland input backends are usable right now."""
        socket = self._ydotool_socket()
        daemon = bool(self.ydotool_bin and os.path.exists(socket))
        hint = None
        if not daemon:
            hint = YDOTOOLD_HINT
        return {
            "hyprland": self.is_hyprland,
            "ydotool_installed": bool(self.ydotool_bin),
            "ydotool_daemon": daemon,
            "ydotool_socket": socket,
            "wtype": bool(self.wtype_bin),
            "pointer_move": "hyprland" if self.is_hyprland else ("ydotool" if daemon else None),
            "buttons": "ydotool" if daemon else None,
            "keyboard_text": "wtype" if self.wtype_bin else None,
            "keyboard_hold": "ydotool" if daemon else None,
            "hint": hint,
        }

    async def mouse_down(
        self, button: str = "left", x: Optional[int] = None, y: Optional[int] = None
    ) -> Dict[str, Any]:
        """Presses and holds a mouse button, optionally after moving the pointer."""
        button_name = button.lower().strip()
        if button_name not in BUTTON_CODES:
            return {"status": "error", "message": f"Unknown button '{button}'."}
        if x is not None or y is not None:
            if x is None or y is None:
                return {"status": "error", "message": "Both x and y are required."}
            moved = await self.move_cursor(x, y)
            if moved.get("status") != "success":
                return moved
        res = await self._ydotool(["click", hex(BUTTON_DOWN | BUTTON_CODES[button_name])])
        if res["code"] == 0:
            return {
                "status": "success",
                "button": button_name,
                "held": True,
                "backend": "ydotool",
                "summary": f"Pressed and holding {button_name} mouse button.",
            }
        return {"status": "error", "message": res["err"] or "Could not press the mouse button."}

    async def mouse_up(self, button: str = "left") -> Dict[str, Any]:
        """Releases a held mouse button."""
        button_name = button.lower().strip()
        if button_name not in BUTTON_CODES:
            return {"status": "error", "message": f"Unknown button '{button}'."}
        res = await self._ydotool(["click", hex(BUTTON_UP | BUTTON_CODES[button_name])])
        if res["code"] == 0:
            return {
                "status": "success",
                "button": button_name,
                "held": False,
                "backend": "ydotool",
                "summary": f"Released {button_name} mouse button.",
            }
        return {"status": "error", "message": res["err"] or "Could not release the mouse button."}

    @staticmethod
    def _resolve_keycode(key: str) -> Optional[int]:
        """Maps a key name such as 'a', 'ctrl', 'F5' or 'space' to an evdev code."""
        name = (key or "").strip().lower()
        if name in KEY_CODES:
            return KEY_CODES[name]
        if len(name) == 1 and name.isalpha():
            return KEY_CODES.get(name)
        if len(name) == 1 and name.isdigit():
            return KEY_CODES.get(name)
        return None

    async def key_down(self, key: str) -> Dict[str, Any]:
        """Presses and holds a key (modifiers included) via the uinput backend."""
        code = self._resolve_keycode(key)
        if code is None:
            return {
                "status": "error",
                "message": f"Unknown key '{key}'. Use a letter, digit, or a name like ctrl, shift, alt, super, space, Return, F5.",
            }
        res = await self._ydotool(["key", f"{code}:1"])
        if res["code"] == 0:
            return {
                "status": "success",
                "key": key,
                "keycode": code,
                "held": True,
                "backend": "ydotool",
                "summary": f"Pressed and holding '{key}'.",
            }
        return {"status": "error", "message": res["err"] or f"Could not press '{key}'."}

    async def key_up(self, key: str) -> Dict[str, Any]:
        """Releases a held key."""
        code = self._resolve_keycode(key)
        if code is None:
            return {"status": "error", "message": f"Unknown key '{key}'."}
        res = await self._ydotool(["key", f"{code}:0"])
        if res["code"] == 0:
            return {
                "status": "success",
                "key": key,
                "keycode": code,
                "held": False,
                "backend": "ydotool",
                "summary": f"Released '{key}'.",
            }
        return {"status": "error", "message": res["err"] or f"Could not release '{key}'."}
