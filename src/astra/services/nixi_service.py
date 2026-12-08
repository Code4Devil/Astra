"""
Nixi Feature Suite Services for Astra 2.0.

Implements:
- To-Do List & Quick Checklists (persistent JSON)
- Water Intake Tracker (daily logging)
- File Shelf (drop files on notch)
- Caffeine / Inhibit Sleep (systemd-inhibit)
- Active Timers, Stopwatch, and Pomodoro Focus Mode
"""

from __future__ import annotations

import asyncio
from datetime import date, datetime
import json
import logging
from pathlib import Path
import shutil
import subprocess
import time
from typing import Any, Dict, List, Optional

from astra.config.xdg import get_data_dir
from astra.events.events import ReminderTriggered

logger = logging.getLogger(__name__)


class NixiService:
    """Manages To-Dos, Water Intake, File Shelf, Caffeine, and Timers."""

    def __init__(self, data_dir: Optional[Path] = None) -> None:
        self.data_dir = data_dir or get_data_dir()
        self.todo_file = self.data_dir / "todo.json"
        self.water_file = self.data_dir / "water.json"
        self.shelf_file = self.data_dir / "shelf.json"
        self._caffeine_proc: Optional[subprocess.Popen] = None
        self._caffeine_until: Optional[float] = None
        self._timers: Dict[str, Dict[str, Any]] = {}
        self._timer_tasks: Dict[str, "asyncio.Task[None]"] = {}
        self._stopwatch_start: Optional[float] = None
        self._stopwatch_running: bool = False
        # Optional collaborators, injected by the daemon at startup.
        self.event_bus: Any = None
        self.voice_pipeline: Any = None
        self._last_alert: Optional[Dict[str, Any]] = None

    def bind(self, event_bus: Any = None, voice_pipeline: Any = None) -> None:
        """Injects the event bus and voice pipeline used to announce fired reminders."""
        if event_bus is not None:
            self.event_bus = event_bus
        if voice_pipeline is not None:
            self.voice_pipeline = voice_pipeline

    # --------------------------------------------------------------------------
    # 1. To-Do List & Quick Lists
    # --------------------------------------------------------------------------
    def get_todos(self) -> List[Dict[str, Any]]:
        """Returns the list of to-do items."""
        if not self.todo_file.exists():
            return []
        try:
            return json.loads(self.todo_file.read_text(encoding="utf-8"))
        except Exception as e:
            logger.warning("Failed to read todo file: %s", e)
            return []

    def add_todo(self, title: str) -> Dict[str, Any]:
        """Adds a new task to the to-do list."""
        todos = self.get_todos()
        item = {
            "id": int(time.time() * 1000),
            "title": title.strip(),
            "done": False,
            "created_at": datetime.now().isoformat(),
        }
        todos.append(item)
        self._save_todos(todos)
        return item

    def toggle_todo(self, item_id: int) -> Optional[Dict[str, Any]]:
        """Toggles the done state of a to-do item."""
        todos = self.get_todos()
        target = None
        for item in todos:
            if item.get("id") == item_id:
                item["done"] = not item.get("done", False)
                target = item
                break
        if target:
            self._save_todos(todos)
        return target

    def delete_todo(self, item_id: int) -> bool:
        """Deletes a to-do item."""
        todos = self.get_todos()
        initial_len = len(todos)
        todos = [i for i in todos if i.get("id") != item_id]
        if len(todos) != initial_len:
            self._save_todos(todos)
            return True
        return False

    def _save_todos(self, todos: List[Dict[str, Any]]) -> None:
        try:
            self.todo_file.parent.mkdir(parents=True, exist_ok=True)
            self.todo_file.write_text(json.dumps(todos, indent=2), encoding="utf-8")
        except Exception as e:
            logger.error("Failed to save todos: %s", e)

    # --------------------------------------------------------------------------
    # 2. Water Intake Tracker
    # --------------------------------------------------------------------------
    def get_water(self) -> Dict[str, Any]:
        """Returns today's water intake status."""
        today = date.today().isoformat()
        data = {"date": today, "count": 0, "target": 8}
        if self.water_file.exists():
            try:
                stored = json.loads(self.water_file.read_text(encoding="utf-8"))
                if stored.get("date") == today:
                    data = stored
            except Exception:
                pass
        return data

    def log_water(self) -> Dict[str, Any]:
        """Logs a glass of water for today."""
        data = self.get_water()
        data["count"] = data.get("count", 0) + 1
        try:
            self.water_file.parent.mkdir(parents=True, exist_ok=True)
            self.water_file.write_text(json.dumps(data, indent=2), encoding="utf-8")
        except Exception as e:
            logger.error("Failed to log water: %s", e)
        return data

    # --------------------------------------------------------------------------
    # 3. File Shelf (Drop files on the Notch)
    # --------------------------------------------------------------------------
    def get_shelf_files(self) -> List[Dict[str, Any]]:
        """Returns the list of files currently on the shelf."""
        if not self.shelf_file.exists():
            return []
        try:
            return json.loads(self.shelf_file.read_text(encoding="utf-8"))
        except Exception:
            return []

    def add_to_shelf(self, file_path: str, filename: Optional[str] = None) -> Dict[str, Any]:
        """Adds a dropped file path to the shelf."""
        files = self.get_shelf_files()
        path_obj = Path(file_path)
        name = filename or path_obj.name or "Dropped File"
        item = {
            "id": int(time.time() * 1000),
            "name": name,
            "path": str(path_obj.resolve()) if path_obj.exists() else file_path,
            "size": path_obj.stat().st_size if path_obj.exists() else 0,
            "added_at": datetime.now().isoformat(),
        }
        # Avoid duplicate paths
        files = [f for f in files if f.get("path") != item["path"]]
        files.insert(0, item)
        if len(files) > 20:
            files = files[:20]
        try:
            self.shelf_file.parent.mkdir(parents=True, exist_ok=True)
            self.shelf_file.write_text(json.dumps(files, indent=2), encoding="utf-8")
        except Exception as e:
            logger.error("Failed to save shelf: %s", e)
        return item

    def remove_from_shelf(self, item_id: int) -> bool:
        """Removes a file from the shelf."""
        files = self.get_shelf_files()
        initial_len = len(files)
        files = [f for f in files if f.get("id") != item_id]
        if len(files) != initial_len:
            try:
                self.shelf_file.write_text(json.dumps(files, indent=2), encoding="utf-8")
                return True
            except Exception:
                pass
        return False

    # --------------------------------------------------------------------------
    # 4. Keep PC Awake (Caffeine)
    # --------------------------------------------------------------------------
    def set_caffeine(self, minutes: int = 60, enable: bool = True) -> Dict[str, Any]:
        """Keeps PC awake using systemd-inhibit."""
        if not enable:
            if self._caffeine_proc and self._caffeine_proc.poll() is None:
                try:
                    self._caffeine_proc.terminate()
                except Exception:
                    pass
            self._caffeine_proc = None
            self._caffeine_until = None
            return {"active": False, "remaining_seconds": 0}

        # Kill existing inhibitor if running
        if self._caffeine_proc and self._caffeine_proc.poll() is None:
            try:
                self._caffeine_proc.terminate()
            except Exception:
                pass

        sec = max(60, minutes * 60)
        self._caffeine_until = time.time() + sec

        inhibit_bin = shutil.which("systemd-inhibit")
        if inhibit_bin:
            try:
                self._caffeine_proc = subprocess.Popen(
                    [
                        inhibit_bin,
                        "--what=idle:sleep:shutdown",
                        "--who=Astra",
                        "--why=User requested keep PC awake",
                        "sleep",
                        str(sec),
                    ],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            except Exception as e:
                logger.warning("Could not run systemd-inhibit: %s", e)

        return {
            "active": True,
            "minutes": minutes,
            "until": self._caffeine_until,
            "remaining_seconds": sec,
        }

    def get_caffeine_status(self) -> Dict[str, Any]:
        """Returns the current caffeine status."""
        if self._caffeine_until and time.time() < self._caffeine_until:
            rem = int(self._caffeine_until - time.time())
            return {"active": True, "remaining_seconds": rem}
        self._caffeine_proc = None
        self._caffeine_until = None
        return {"active": False, "remaining_seconds": 0}

    # --------------------------------------------------------------------------
    # 5. System Quick Info (Volume, Brightness, Battery)
    # --------------------------------------------------------------------------
    def get_system_glance(self) -> Dict[str, Any]:
        """Reads volume, brightness, and battery levels for the notch."""
        glance: Dict[str, Any] = {
            "volume": 50,
            "brightness": 70,
            "battery": None,
            "charging": False,
        }

        # 1. Volume via wpctl
        if shutil.which("wpctl"):
            try:
                res = subprocess.run(["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"], capture_output=True, text=True, check=False)
                # Output format: "Volume: 0.65" or "Volume: 0.65 [MUTED]"
                parts = res.stdout.strip().split()
                if len(parts) >= 2:
                    val = float(parts[1])
                    glance["volume"] = int(val * 100)
                    glance["muted"] = "[MUTED]" in res.stdout
            except Exception:
                pass

        # 2. Brightness via brightnessctl
        if shutil.which("brightnessctl"):
            try:
                res = subprocess.run(["brightnessctl", "g"], capture_output=True, text=True, check=False)
                max_res = subprocess.run(["brightnessctl", "m"], capture_output=True, text=True, check=False)
                cur = float(res.stdout.strip())
                max_val = float(max_res.stdout.strip())
                if max_val > 0:
                    glance["brightness"] = int((cur / max_val) * 100)
            except Exception:
                pass

        # 3. Battery via sysfs
        bat_dir = Path("/sys/class/power_supply")
        if bat_dir.exists():
            for p in bat_dir.glob("BAT*"):
                cap_file = p / "capacity"
                stat_file = p / "status"
                if cap_file.exists():
                    try:
                        glance["battery"] = int(cap_file.read_text().strip())
                        status_str = stat_file.read_text().strip() if stat_file.exists() else ""
                        glance["charging"] = status_str.lower() in ("charging", "full")
                        break
                    except Exception:
                        pass

        return glance

    # --------------------------------------------------------------------------
    # 6. Timers, Focus Sessions & Reminders
    # --------------------------------------------------------------------------
    def list_timers(self) -> List[Dict[str, Any]]:
        """Returns all currently running timers with live remaining seconds."""
        now = time.time()
        out: List[Dict[str, Any]] = []
        for item in self._timers.values():
            enriched = dict(item)
            enriched["remaining"] = max(0, int(round(item["ends_at"] - now)))
            out.append(enriched)
        return out

    def get_last_alert(self) -> Optional[Dict[str, Any]]:
        """Returns the most recently fired timer/reminder alert."""
        return self._last_alert

    def start_timer(self, seconds: float, label: str = "Timer", kind: str = "timer") -> Dict[str, Any]:
        """
        Starts a countdown timer, focus session, or reminder.

        :param seconds: Duration in seconds before the timer fires.
        :param label: Human-readable label, also spoken as the reminder text.
        :param kind: One of "timer", "focus", "break", or "reminder".
        """
        try:
            secs = max(1, int(round(float(seconds))))
        except (TypeError, ValueError):
            secs = 60
        timer_id = f"t{int(time.time() * 1000)}"
        item: Dict[str, Any] = {
            "id": timer_id,
            "label": (label or "Timer").strip() or "Timer",
            "kind": kind or "timer",
            "seconds": secs,
            "ends_at": time.time() + secs,
        }
        self._timers[timer_id] = item
        try:
            loop = asyncio.get_running_loop()
            self._timer_tasks[timer_id] = loop.create_task(self._run_timer(timer_id))
        except RuntimeError:
            logger.warning("start_timer called without a running event loop; will not fire")
        return dict(item, remaining=secs)

    def cancel_timer(self, timer_id: str) -> bool:
        """Cancels a running timer by id."""
        existed = timer_id in self._timers
        self._timers.pop(timer_id, None)
        task = self._timer_tasks.pop(timer_id, None)
        if task:
            task.cancel()
        return existed

    async def _run_timer(self, timer_id: str) -> None:
        item = self._timers.get(timer_id)
        if not item:
            return
        try:
            await asyncio.sleep(max(0.0, item["ends_at"] - time.time()))
        except asyncio.CancelledError:
            raise
        self._timers.pop(timer_id, None)
        self._timer_tasks.pop(timer_id, None)
        await self._fire_alert(item)

    async def _fire_alert(self, item: Dict[str, Any]) -> None:
        """Announces a completed timer/reminder via TTS and the event bus."""
        kind = item.get("kind", "timer")
        label = item.get("label", "Timer")
        if kind == "reminder":
            text = label
        elif kind == "focus":
            text = "Focus session complete. Starting a five minute break."
        elif kind == "break":
            text = "Break is over. Ready to focus."
        else:
            text = f"{label} finished."
        self._last_alert = {"text": text, "kind": kind, "label": label, "at": time.time()}
        if self.event_bus:
            try:
                self.event_bus.publish_nowait(ReminderTriggered(reminder_id=item.get("id", ""), title=text))
            except Exception as e:
                logger.warning("Could not publish reminder event: %s", e)
        if self.voice_pipeline:
            try:
                await self.voice_pipeline.speak_text(text, play_audio=True)
            except Exception as e:
                logger.warning("Could not speak timer alert: %s", e)
        if kind == "focus":
            self.start_timer(300, "Break", "break")
