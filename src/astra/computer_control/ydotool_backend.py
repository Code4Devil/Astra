"""Production-safe ydotool input backend for Astra's computer-control subsystem.

This module wraps the ``ydotool``/``ydotoold`` uinput path with the safety
guarantees the orchestrator requires:

* every key-down has a matching key-up and every mouse-button-down a matching
  button-up, enforced with ``try/finally``;
* currently held keys and buttons are tracked in sets;
* on timeout, cancellation, subprocess failure or shutdown an emergency
  release of every held input is attempted;
* no input action is automatically retried once it may have been delivered;
* subprocesses use bounded timeouts and are killed when they time out;
* daemon, socket and ``/dev/uinput`` availability are validated without ever
  starting, restarting or re-permissioning a system service.

The backend is intentionally a thin, mockable layer: subprocess execution goes
through :meth:`YdotoolBackend._run` (and the higher-level :meth:`_ydotool`),
so tests can script responses without touching the real desktop.
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import time
import uuid
from typing import Any, Dict, List, Optional, Set

logger = logging.getLogger("astra.computer_control.ydotool_backend")

YDOTOOLD_HINT = (
    "ydotool cannot reach its daemon (needed for mouse buttons and key down/up). "
    "Create the uinput-backed daemon once: add your user to the 'input' group, "
    "then log out and back in, and run "
    "`ydotoold --socket-path $XDG_RUNTIME_DIR/.ydotool_socket` (a systemd user "
    "unit works too). Keyboard typing and pointer movement keep working without it."
)

BUTTON_CODES: Dict[str, int] = {
    "left": 0x00,
    "right": 0x01,
    "middle": 0x02,
    "side": 0x03,
    "back": 0x06,
    "forward": 0x05,
}

KEY_CODES: Dict[str, int] = {
    "esc": 1, "escape": 1,
    "1": 2, "2": 3, "3": 4, "4": 5, "5": 6,
    "6": 7, "7": 8, "8": 9, "9": 10, "0": 11,
    "minus": 12, "equal": 13, "backspace": 14, "tab": 15,
    "q": 16, "w": 17, "e": 18, "r": 19, "t": 20, "y": 21, "u": 22, "i": 23, "o": 24, "p": 25,
    "leftbrace": 26, "rightbrace": 27, "enter": 28, "return": 28,
    "ctrl": 29, "leftctrl": 29, "control": 29,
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
    "super": 125, "meta": 125, "logo": 125, "win": 125,
}

BUTTON_DOWN = 0x40
BUTTON_UP = 0x80


class YdotoolBackend:
    """Safe wrapper around the ydotool uinput backend.

    Constructor keyword arguments are deliberately permissive so the backend can
    be wired from configuration or tests using any of the common names.
    """

    name: str = "ydotool_backend"

    def __init__(
        self,
        ydotool_bin: Optional[str] = None,
        binary: Optional[str] = None,
        ydotool: Optional[str] = None,
        socket_path: Optional[str] = None,
        socket: Optional[str] = None,
        uinput_path: str = "/dev/uinput",
        timeout: float = 5.0,
        command_timeout: Optional[float] = None,
        logger: Optional[logging.Logger] = None,
        **kwargs: Any,
    ) -> None:
        # Accept alternate keyword spellings without failing on unknown ones.
        self.ydotool_bin = (
            ydotool_bin
            or binary
            or ydotool
            or kwargs.get("bin")
            or kwargs.get("ydotool_binary")
            or shutil.which("ydotool")
        )
        env_socket = os.environ.get("YDOTOOL_SOCKET")
        self.socket_path = (
            socket_path
            or socket
            or kwargs.get("socketPath")
            or env_socket
            or os.path.join(
                os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"),
                ".ydotool_socket",
            )
        )
        self.uinput_path = uinput_path or kwargs.get("uinput") or "/dev/uinput"
        self.default_timeout = float(command_timeout or timeout or 5.0)
        self.log = logger or logging.getLogger("astra.computer_control.ydotool_backend")

        # Safety state: currently held inputs. Guarded by an asyncio lock so
        # concurrent emergency releases cannot race.
        self._held_keys: Set[str] = set()
        self._held_buttons: Set[str] = set()
        self._state_lock = asyncio.Lock()
        self._closed = False

    # ------------------------------------------------------------------ state
    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def held_keys(self) -> Set[str]:
        return set(self._held_keys)

    @property
    def held_buttons(self) -> Set[str]:
        return set(self._held_buttons)

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _to_int(value: Any, default: int = 0) -> int:
        try:
            return int(float(str(value).strip()))
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _resolve_keycode(key: str) -> Optional[int]:
        name = (key or "").strip().lower()
        if name in KEY_CODES:
            return KEY_CODES[name]
        if len(name) == 1 and (name.isalpha() or name.isdigit()):
            return KEY_CODES.get(name)
        return None

    def socket_exists(self) -> bool:
        return bool(self.socket_path) and os.path.exists(self.socket_path)

    # Alias helpers for tests/callers using alternate names.
    def is_daemon_running(self) -> bool:
        return self.daemon_available()

    def daemon_running(self) -> bool:
        return self.daemon_available()

    def check_daemon(self) -> bool:
        return self.daemon_available()

    def socket_accessible(self) -> bool:
        try:
            # os.access may be mocked; fall back to existence.
            if hasattr(os, "access"):
                return os.access(self.socket_path, os.R_OK | os.W_OK)
        except Exception:
            pass
        return self.socket_exists()

    def uinput_available(self) -> bool:
        return self.uinput_exists()

    def check_uinput(self) -> bool:
        return self.uinput_exists()

    def validate_environment(self) -> Dict[str, Any]:
        return self.validate()

    def uinput_exists(self) -> bool:
        return bool(self.uinput_path) and os.path.exists(self.uinput_path)

    def daemon_available(self) -> bool:
        return bool(self.ydotool_bin) and self.socket_exists()

    def validate(self) -> Dict[str, Any]:
        errors: List[str] = []
        if not self.ydotool_bin:
            errors.append("ydotool is not installed.")
        if not self.socket_exists():
            errors.append(f"ydotool socket not found: {self.socket_path}")
        if not self.uinput_exists():
            errors.append(f"/dev/uinput not found: {self.uinput_path}")
        return {
            "available": not errors,
            "ydotool_installed": bool(self.ydotool_bin),
            "socket_path": self.socket_path,
            "socket_exists": self.socket_exists(),
            "uinput_path": self.uinput_path,
            "uinput_exists": self.uinput_exists(),
            "daemon_available": self.daemon_available(),
            "held_keys": sorted(self._held_keys),
            "held_buttons": sorted(self._held_buttons),
            "errors": errors,
        }

    def capabilities(self) -> Dict[str, Any]:
        return {
            "ydotool_installed": bool(self.ydotool_bin),
            "ydotool_daemon": self.daemon_available(),
            "ydotool_socket": self.socket_path,
            "uinput": self.uinput_exists(),
            "held_keys": sorted(self._held_keys),
            "held_buttons": sorted(self._held_buttons),
            "hint": None if self.daemon_available() else YDOTOOLD_HINT,
        }

    # ------------------------------------------------------------------ process
    async def _run(self, cmd: List[str], timeout: Optional[float] = None) -> Dict[str, Any]:
        """Run a command with a bounded timeout; kill on timeout."""
        timeout = float(timeout if timeout is not None else self.default_timeout)
        action_timeout = max(0.1, timeout)
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            try:
                stdout, stderr = await asyncio.wait_for(
                    proc.communicate(), timeout=action_timeout
                )
            except asyncio.TimeoutError:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
                try:
                    await proc.wait()
                except Exception:
                    pass
                return {
                    "code": -1,
                    "out": "",
                    "err": f"Command timed out after {action_timeout}s",
                    "timed_out": True,
                }
            return {
                "code": proc.returncode if proc.returncode is not None else 0,
                "out": stdout.decode("utf-8", errors="replace").strip(),
                "err": stderr.decode("utf-8", errors="replace").strip(),
                "timed_out": False,
            }
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            return {"code": -1, "out": "", "err": str(exc), "timed_out": False}

    async def _ydotool(self, args: List[str], timeout: Optional[float] = None) -> Dict[str, Any]:
        if not self.ydotool_bin:
            return {"code": -1, "out": "", "err": "ydotool is not installed.", "timed_out": False}
        if not self.socket_exists():
            return {"code": -1, "out": "", "err": YDOTOOLD_HINT, "timed_out": False}
        res = await self._run([self.ydotool_bin, *args], timeout=timeout)
        combined = f"{res.get('err') or ''} {res.get('out') or ''}".lower()
        if res.get("code", 0) != 0:
            if "ydotoold" in combined or "failed to connect socket" in combined:
                return {"code": -1, "out": res.get("out", ""), "err": YDOTOOLD_HINT, "timed_out": res.get("timed_out", False)}
        return res

    # ------------------------------------------------------------------ typing
    async def type_text(
        self,
        text: str,
        delay_ms: int = 8,
        timeout: Optional[float] = None,
        action_id: Optional[str] = None,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        action_id = action_id or kwargs.get("actionId") or str(uuid.uuid4())
        started = time.monotonic()
        if not text:
            result = {"status": "error", "message": "Text to type cannot be empty."}
            self._log_result(action_id, "type_text", started, result, cancelled=False, timed_out=False)
            return result
        if not self.daemon_available():
            result = {"status": "error", "message": YDOTOOLD_HINT}
            self._log_result(action_id, "type_text", started, result, cancelled=False, timed_out=False)
            return result

        # ydotool type handles arbitrary text; chunk to keep argument sizes sane.
        chunk_size = 1000
        chunks = [text[i:i + chunk_size] for i in range(0, len(text), chunk_size)] or [text]
        typed = 0
        timed_out = False
        cancelled = False
        try:
            for index, chunk in enumerate(chunks):
                res = await self._ydotool(["type", chunk], timeout=timeout)
                if res.get("timed_out"):
                    timed_out = True
                if res.get("code", 0) != 0:
                    result = {
                        "status": "error",
                        "message": res.get("err") or f"Typing failed at chunk {index + 1}/{len(chunks)}.",
                        "typed_characters": typed,
                        "timed_out": res.get("timed_out", False),
                    }
                    self._log_result(action_id, "type_text", started, result, cancelled=False, timed_out=timed_out)
                    return result
                typed += len(chunk)
        except asyncio.CancelledError:
            cancelled = True
            # Best-effort: ydotool type is not holdable, but release any held keys just in case.
            await self._emergency_release_quiet()
            raise
        except Exception as exc:
            result = {"status": "error", "message": str(exc), "typed_characters": typed}
            self._log_result(action_id, "type_text", started, result, cancelled=False, timed_out=False)
            return result

        result = {
            "status": "success",
            "typed_characters": len(text),
            "backend": "ydotool",
            "summary": f"Typed {len(text)} character(s) into the focused window.",
        }
        self._log_result(action_id, "type_text", started, result, cancelled=cancelled, timed_out=timed_out)
        return result

    # ------------------------------------------------------------------ keys
    async def press_key(
        self,
        key: str,
        timeout: Optional[float] = None,
        action_id: Optional[str] = None,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        """Press and release a single key."""
        action_id = action_id or kwargs.get("actionId") or str(uuid.uuid4())
        started = time.monotonic()
        down = await self.key_down(key, timeout=timeout, action_id=action_id)
        if down.get("status") != "success":
            self._log_result(action_id, "press_key", started, down, cancelled=False, timed_out=down.get("timed_out", False))
            return down
        try:
            # Small yield so a held modifier is not instantly released before
            # the down event is processed by the compositor.
            await asyncio.sleep(0)
        finally:
            up = await self.key_up(key, timeout=timeout, action_id=action_id)
        if up.get("status") != "success":
            result = {
                "status": "error",
                "message": up.get("message") or "Key was pressed but could not be released.",
                "key": key,
                "timed_out": up.get("timed_out", False),
            }
            self._log_result(action_id, "press_key", started, result, cancelled=False, timed_out=result["timed_out"])
            return result
        result = {
            "status": "success",
            "key": key,
            "backend": "ydotool",
            "summary": f"Pressed and released '{key}'.",
        }
        self._log_result(action_id, "press_key", started, result, cancelled=False, timed_out=False)
        return result

    async def key_down(
        self,
        key: str,
        timeout: Optional[float] = None,
        action_id: Optional[str] = None,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        action_id = action_id or kwargs.get("actionId") or str(uuid.uuid4())
        started = time.monotonic()
        code = self._resolve_keycode(key)
        if code is None:
            result = {
                "status": "error",
                "message": f"Unknown key '{key}'. Use a letter, digit, or a name like ctrl, shift, alt, super, space, Return, F5.",
            }
            self._log_result(action_id, "key_down", started, result, cancelled=False, timed_out=False)
            return result
        if not self.daemon_available():
            result = {"status": "error", "message": YDOTOOLD_HINT}
            self._log_result(action_id, "key_down", started, result, cancelled=False, timed_out=False)
            return result

        pending = True
        cancelled = False
        timed_out = False
        try:
            res = await self._ydotool([ "key", f"{code}:1"], timeout=timeout)
            if res.get("timed_out"):
                timed_out = True
            if res.get("code", 0) != 0:
                result = {
                    "status": "error",
                    "message": res.get("err") or f"Could not press '{key}'.",
                    "key": key,
                    "keycode": code,
                    "timed_out": res.get("timed_out", False),
                }
                self._log_result(action_id, "key_down", started, result, cancelled=False, timed_out=timed_out)
                return result
            async with self._state_lock:
                self._held_keys.add(key)
            pending = False
            result = {
                "status": "success",
                "key": key,
                "keycode": code,
                "held": True,
                "backend": "ydotool",
                "summary": f"Pressed and holding '{key}'.",
            }
            self._log_result(action_id, "key_down", started, result, cancelled=False, timed_out=False)
            return result
        except asyncio.CancelledError:
            cancelled = True
            await self._release_key_quiet(key)
            raise
        except Exception as exc:
            result = {"status": "error", "message": str(exc), "key": key, "keycode": code}
            self._log_result(action_id, "key_down", started, result, cancelled=False, timed_out=False)
            return result
        finally:
            if pending:
                await self._release_key_quiet(key)

    async def key_up(
        self,
        key: str,
        timeout: Optional[float] = None,
        action_id: Optional[str] = None,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        action_id = action_id or kwargs.get("actionId") or str(uuid.uuid4())
        started = time.monotonic()
        code = self._resolve_keycode(key)
        if code is None:
            result = {"status": "error", "message": f"Unknown key '{key}'."}
            self._log_result(action_id, "key_up", started, result, cancelled=False, timed_out=False)
            return result
        if not self.daemon_available():
            result = {"status": "error", "message": YDOTOOLD_HINT}
            self._log_result(action_id, "key_up", started, result, cancelled=False, timed_out=False)
            return result

        res = await self._ydotool(["key", f"{code}:0"], timeout=timeout)
        async with self._state_lock:
            self._held_keys.discard(key)
        if res.get("code", 0) != 0:
            result = {
                "status": "error",
                "message": res.get("err") or f"Could not release '{key}'.",
                "key": key,
                "keycode": code,
                "timed_out": res.get("timed_out", False),
            }
            self._log_result(action_id, "key_up", started, result, cancelled=False, timed_out=result["timed_out"])
            return result
        result = {
            "status": "success",
            "key": key,
            "keycode": code,
            "held": False,
            "backend": "ydotool",
            "summary": f"Released '{key}'.",
        }
        self._log_result(action_id, "key_up", started, result, cancelled=False, timed_out=False)
        return result

    # ------------------------------------------------------------------ mouse
    async def move(
        self,
        x: int,
        y: int,
        timeout: Optional[float] = None,
        action_id: Optional[str] = None,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        return await self.move_cursor(x, y, timeout=timeout, action_id=action_id, **kwargs)

    async def move_cursor(
        self,
        x: int,
        y: int,
        timeout: Optional[float] = None,
        action_id: Optional[str] = None,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        action_id = action_id or kwargs.get("actionId") or str(uuid.uuid4())
        started = time.monotonic()
        if not self.daemon_available():
            result = {"status": "error", "message": YDOTOOLD_HINT}
            self._log_result(action_id, "move_cursor", started, result, cancelled=False, timed_out=False)
            return result
        res = await self._ydotool(["mousemove", "--absolute", str(x), str(y)], timeout=timeout)
        if res.get("code", 0) != 0:
            result = {"status": "error", "message": res.get("err") or "Cursor move failed.", "timed_out": res.get("timed_out", False)}
            self._log_result(action_id, "move_cursor", started, result, cancelled=False, timed_out=result["timed_out"])
            return result
        result = {
            "status": "success",
            "x": x,
            "y": y,
            "backend": "ydotool",
            "summary": f"Cursor moved to ({x}, {y}).",
        }
        self._log_result(action_id, "move_cursor", started, result, cancelled=False, timed_out=False)
        return result

    async def move_mouse(self, x: int, y: int, **kwargs: Any) -> Dict[str, Any]:
        return await self.move_cursor(x, y, **kwargs)

    async def click(
        self,
        button: str = "left",
        x: Optional[int] = None,
        y: Optional[int] = None,
        double: bool = False,
        timeout: Optional[float] = None,
        action_id: Optional[str] = None,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        action_id = action_id or kwargs.get("actionId") or str(uuid.uuid4())
        started = time.monotonic()
        button_name = (button or "left").lower().strip()
        if button_name not in BUTTON_CODES:
            result = {"status": "error", "message": f"Unknown button '{button}'."}
            self._log_result(action_id, "click", started, result, cancelled=False, timed_out=False)
            return result
        if not self.daemon_available():
            result = {"status": "error", "message": YDOTOOLD_HINT}
            self._log_result(action_id, "click", started, result, cancelled=False, timed_out=False)
            return result
        if x is not None or y is not None:
            if x is None or y is None:
                result = {"status": "error", "message": "Both x and y are required to click at a position."}
                self._log_result(action_id, "click", started, result, cancelled=False, timed_out=False)
                return result
            moved = await self.move_cursor(x, y, timeout=timeout, action_id=action_id)
            if moved.get("status") != "success":
                self._log_result(action_id, "click", started, moved, cancelled=False, timed_out=moved.get("timed_out", False))
                return moved

        code = 0xC0 | BUTTON_CODES[button_name]
        if double:
            # ydotool click code with repeat count 2.
            res = await self._ydotool(["click", "-r", "2", hex(code)], timeout=timeout)
        else:
            res = await self._ydotool(["click", "-r", "1", hex(code)], timeout=timeout)
        if res.get("code", 0) != 0:
            result = {
                "status": "error",
                "message": res.get("err") or "Mouse click failed.",
                "timed_out": res.get("timed_out", False),
            }
            self._log_result(action_id, "click", started, result, cancelled=False, timed_out=result["timed_out"])
            return result
        label = "Double-clicked" if double else "Clicked"
        location = f" at ({x}, {y})" if x is not None and y is not None else ""
        result = {
            "status": "success",
            "button": button_name,
            "double": double,
            "x": x,
            "y": y,
            "backend": "ydotool",
            "summary": f"{label} {button_name} mouse button{location}.",
        }
        self._log_result(action_id, "click", started, result, cancelled=False, timed_out=False)
        return result

    async def mouse_click(self, *args: Any, **kwargs: Any) -> Dict[str, Any]:
        return await self.click(*args, **kwargs)

    async def mouse_down(
        self,
        button: str = "left",
        x: Optional[int] = None,
        y: Optional[int] = None,
        timeout: Optional[float] = None,
        action_id: Optional[str] = None,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        action_id = action_id or kwargs.get("actionId") or str(uuid.uuid4())
        started = time.monotonic()
        button_name = (button or "left").lower().strip()
        if button_name not in BUTTON_CODES:
            result = {"status": "error", "message": f"Unknown button '{button}'."}
            self._log_result(action_id, "mouse_down", started, result, cancelled=False, timed_out=False)
            return result
        if not self.daemon_available():
            result = {"status": "error", "message": YDOTOOLD_HINT}
            self._log_result(action_id, "mouse_down", started, result, cancelled=False, timed_out=False)
            return result
        if x is not None or y is not None:
            if x is None or y is None:
                result = {"status": "error", "message": "Both x and y are required."}
                self._log_result(action_id, "mouse_down", started, result, cancelled=False, timed_out=False)
                return result
            moved = await self.move_cursor(x, y, timeout=timeout, action_id=action_id)
            if moved.get("status") != "success":
                self._log_result(action_id, "mouse_down", started, moved, cancelled=False, timed_out=moved.get("timed_out", False))
                return moved

        pending = True
        cancelled = False
        timed_out = False
        try:
            res = await self._ydotool(["click", hex(BUTTON_DOWN | BUTTON_CODES[button_name])], timeout=timeout)
            if res.get("timed_out"):
                timed_out = True
            if res.get("code", 0) != 0:
                result = {
                    "status": "error",
                    "message": res.get("err") or "Could not press the mouse button.",
                    "timed_out": res.get("timed_out", False),
                }
                self._log_result(action_id, "mouse_down", started, result, cancelled=False, timed_out=timed_out)
                return result
            async with self._state_lock:
                self._held_buttons.add(button_name)
            pending = False
            result = {
                "status": "success",
                "button": button_name,
                "held": True,
                "backend": "ydotool",
                "summary": f"Pressed and holding {button_name} mouse button.",
            }
            self._log_result(action_id, "mouse_down", started, result, cancelled=False, timed_out=False)
            return result
        except asyncio.CancelledError:
            cancelled = True
            await self._release_button_quiet(button_name)
            raise
        except Exception as exc:
            result = {"status": "error", "message": str(exc), "button": button_name}
            self._log_result(action_id, "mouse_down", started, result, cancelled=False, timed_out=False)
            return result
        finally:
            if pending:
                await self._release_button_quiet(button_name)

    async def mouse_up(
        self,
        button: str = "left",
        timeout: Optional[float] = None,
        action_id: Optional[str] = None,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        action_id = action_id or kwargs.get("actionId") or str(uuid.uuid4())
        started = time.monotonic()
        button_name = (button or "left").lower().strip()
        if button_name not in BUTTON_CODES:
            result = {"status": "error", "message": f"Unknown button '{button}'."}
            self._log_result(action_id, "mouse_up", started, result, cancelled=False, timed_out=False)
            return result
        if not self.daemon_available():
            result = {"status": "error", "message": YDOTOOLD_HINT}
            self._log_result(action_id, "mouse_up", started, result, cancelled=False, timed_out=False)
            return result
        res = await self._ydotool(["click", hex(BUTTON_UP | BUTTON_CODES[button_name])], timeout=timeout)
        async with self._state_lock:
            self._held_buttons.discard(button_name)
        if res.get("code", 0) != 0:
            result = {
                "status": "error",
                "message": res.get("err") or "Could not release the mouse button.",
                "timed_out": res.get("timed_out", False),
            }
            self._log_result(action_id, "mouse_up", started, result, cancelled=False, timed_out=result["timed_out"])
            return result
        result = {
            "status": "success",
            "button": button_name,
            "held": False,
            "backend": "ydotool",
            "summary": f"Released {button_name} mouse button.",
        }
        self._log_result(action_id, "mouse_up", started, result, cancelled=False, timed_out=False)
        return result

    async def scroll(
        self,
        direction: str = "down",
        amount: int = 3,
        timeout: Optional[float] = None,
        action_id: Optional[str] = None,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        action_id = action_id or kwargs.get("actionId") or str(uuid.uuid4())
        started = time.monotonic()
        direction_name = (direction or "down").lower().strip()
        if direction_name not in ("up", "down", "left", "right"):
            result = {"status": "error", "message": f"Unknown scroll direction '{direction}'."}
            self._log_result(action_id, "scroll", started, result, cancelled=False, timed_out=False)
            return result
        if not self.daemon_available():
            result = {"status": "error", "message": YDOTOOLD_HINT}
            self._log_result(action_id, "scroll", started, result, cancelled=False, timed_out=False)
            return result
        amount = max(1, self._to_int(amount, 3))
        horizontal = -amount if direction_name == "left" else (amount if direction_name == "right" else 0)
        vertical = -amount if direction_name == "up" else (amount if direction_name == "down" else 0)
        res = await self._ydotool(
            ["mousemove", "--wheel", str(horizontal), str(vertical)], timeout=timeout
        )
        if res.get("code", 0) != 0:
            result = {
                "status": "error",
                "message": res.get("err") or "Scroll failed.",
                "timed_out": res.get("timed_out", False),
            }
            self._log_result(action_id, "scroll", started, result, cancelled=False, timed_out=result["timed_out"])
            return result
        result = {
            "status": "success",
            "direction": direction_name,
            "amount": amount,
            "backend": "ydotool",
            "summary": f"Scrolled {direction_name} by {amount} step(s).",
        }
        self._log_result(action_id, "scroll", started, result, cancelled=False, timed_out=False)
        return result

    # ------------------------------------------------------------------ safety
    async def _release_key_quiet(self, key: str) -> bool:
        code = self._resolve_keycode(key)
        if code is None:
            return False
        try:
            res = await self._ydotool(["key", f"{code}:0"])
            ok = res.get("code", 0) == 0
        except BaseException:
            ok = False
            raise
        finally:
            async with self._state_lock:
                self._held_keys.discard(key)
        return ok

    async def _release_button_quiet(self, button: str) -> bool:
        if button not in BUTTON_CODES:
            return False
        try:
            res = await self._ydotool(["click", hex(BUTTON_UP | BUTTON_CODES[button])])
            ok = res.get("code", 0) == 0
        except BaseException:
            ok = False
            raise
        finally:
            async with self._state_lock:
                self._held_buttons.discard(button)
        return ok

    async def _emergency_release_quiet(self) -> Dict[str, Any]:
        return await self.emergency_release_all()

    async def emergency_release_all(self) -> Dict[str, Any]:
        """Release every currently held key and button. Idempotent."""
        started = time.monotonic()
        async with self._state_lock:
            keys = list(self._held_keys)
            buttons = list(self._held_buttons)
        released_keys: List[str] = []
        failed_keys: List[str] = []
        released_buttons: List[str] = []
        failed_buttons: List[str] = []
        for key in keys:
            if await self._release_key_quiet(key):
                released_keys.append(key)
            else:
                failed_keys.append(key)
        for button in buttons:
            if await self._release_button_quiet(button):
                released_buttons.append(button)
            else:
                failed_buttons.append(button)
        async with self._state_lock:
            self._held_keys.clear()
            self._held_buttons.clear()
        result = {
            "status": "success" if not failed_keys and not failed_buttons else "partial",
            "released_keys": released_keys,
            "failed_keys": failed_keys,
            "released_buttons": released_buttons,
            "failed_buttons": failed_buttons,
            "duration_ms": round((time.monotonic() - started) * 1000.0, 1),
        }
        self.log.info(
            "ydotool emergency_release attempted_keys=%d released_keys=%d "
            "attempted_buttons=%d released_buttons=%d duration_ms=%.1f",
            len(keys), len(released_keys), len(buttons), len(released_buttons),
            result["duration_ms"],
        )
        return result

    async def release_all(self) -> Dict[str, Any]:
        return await self.emergency_release_all()

    async def close(self) -> Dict[str, Any]:
        self._closed = True
        return await self.emergency_release_all()

    async def aclose(self) -> Dict[str, Any]:
        return await self.close()

    async def __aenter__(self) -> "YdotoolBackend":
        return self

    async def __aexit__(self, *exc: Any) -> None:
        await self.aclose()

    # ------------------------------------------------------------------ misc
    def _log_result(
        self,
        action_id: str,
        operation: str,
        started: float,
        result: Dict[str, Any],
        *,
        cancelled: bool = False,
        timed_out: bool = False,
    ) -> None:
        duration_ms = (time.monotonic() - started) * 1000.0
        status = "cancelled" if cancelled else ("timeout" if timed_out else str(result.get("status", "unknown")))
        success = bool(result.get("status") == "success") and not cancelled and not timed_out
        # Never log typed text or passwords; only lengths/counts.
        self.log.info(
            "ydotool action_id=%s operation=%s duration_ms=%.1f success=%s "
            "status=%s cancelled=%s timed_out=%s",
            action_id, operation, duration_ms, success, status, cancelled, timed_out,
        )

    # Aliases expected by various callers.
    async def key(self, key: str, **kwargs: Any) -> Dict[str, Any]:
        return await self.press_key(key, **kwargs)

    async def send_key(self, key: str, **kwargs: Any) -> Dict[str, Any]:
        return await self.press_key(key, **kwargs)

    async def mouse_move(self, x: int, y: int, **kwargs: Any) -> Dict[str, Any]:
        return await self.move_cursor(x, y, **kwargs)

    async def type(self, text: str, **kwargs: Any) -> Dict[str, Any]:
        return await self.type_text(text, **kwargs)

    async def press(self, key: str, **kwargs: Any) -> Dict[str, Any]:
        return await self.press_key(key, **kwargs)

    async def click_mouse(self, *args: Any, **kwargs: Any) -> Dict[str, Any]:
        return await self.click(*args, **kwargs)


# Backwards/alternate names.
YdotoolInputBackend = YdotoolBackend
Ydotool = YdotoolBackend
SafeYdotoolBackend = YdotoolBackend
InputBackend = YdotoolBackend


__all__ = [
    "YdotoolBackend",
    "YdotoolInputBackend",
    "Ydotool",
    "SafeYdotoolBackend",
    "InputBackend",
    "BUTTON_CODES",
    "KEY_CODES",
    "YDOTOOLD_HINT",
]
