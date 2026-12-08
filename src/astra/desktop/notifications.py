"""
Smart Notification Management Engine for Astra 2.0.

Provides intelligent notification handling for CachyOS Linux (Hyprland) and Android:
- Priority-based classification (LOW, NORMAL, HIGH, CRITICAL)
- Multi-target dispatch (Linux desktop notify-send, Android phone via KDE Connect)
- Duplicate suppression and debouncing
- Configurable Quiet Hours (silencing non-critical alerts)
- In-memory & persistent notification history and status tracking
- Optional voice announcements for high/critical notifications
"""

from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass, field
from datetime import datetime, time as dtime
from enum import Enum
import hashlib
import json
import logging
from pathlib import Path
import re
import time
from typing import Any, Callable, Dict, List, Optional, Tuple, Union
import uuid

from astra.config.xdg import get_data_dir
from astra.desktop.system_control import SystemControl

logger = logging.getLogger("astra.desktop.notifications")


class NotificationPriority(str, Enum):
    """Urgency level for smart notifications."""
    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"
    CRITICAL = "critical"

    @classmethod
    def from_str(cls, val: Optional[str]) -> NotificationPriority:
        if not val:
            return cls.NORMAL
        norm = str(val).lower().strip()
        for member in cls:
            if member.value == norm:
                return member
        return cls.NORMAL


class NotificationTarget(str, Enum):
    """Target endpoint for notification dispatch."""
    DESKTOP = "desktop"
    ANDROID = "android"
    BOTH = "both"

    @classmethod
    def from_str(cls, val: Optional[str]) -> NotificationTarget:
        if not val:
            return cls.DESKTOP
        norm = str(val).lower().strip()
        if norm in ("android", "phone", "mobile"):
            return cls.ANDROID
        if norm in ("both", "all"):
            return cls.BOTH
        return cls.DESKTOP


@dataclass
class NotificationItem:
    """Represents a discrete notification in Astra."""
    id: str
    title: str
    body: str
    priority: NotificationPriority
    source: str = "astra"
    category: str = "general"
    timestamp: float = field(default_factory=time.time)
    read: bool = False
    silenced: bool = False
    announced: bool = False
    repeat_count: int = 1
    targets: List[str] = field(default_factory=lambda: ["desktop"])
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        res = asdict(self)
        res["priority"] = self.priority.value
        res["formatted_time"] = datetime.fromtimestamp(self.timestamp).strftime("%Y-%m-%d %H:%M:%S")
        return res

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> NotificationItem:
        d = dict(data)
        d.pop("formatted_time", None)
        if "priority" in d:
            d["priority"] = NotificationPriority.from_str(d["priority"])
        return cls(**d)


class SmartNotificationManager:
    """
    Intelligent notification dispatcher, prioritizing alerts, suppressing spam,
    respecting quiet hours, and managing persistent history.
    """

    CRITICAL_KEYWORDS = {
        "emergency", "critical", "security challenge", "security alert",
        "unauthorized", "fire", "breach", "alarm", "danger"
    }

    HIGH_KEYWORDS = {
        "incoming call", "missed call", "call from", "sms from", "urgent",
        "meeting in", "calendar alert", "reminder", "failed", "error", "warning"
    }

    LOW_KEYWORDS = {
        "telemetry", "sync", "syncing", "cached", "background", "debug",
        "info", "routine", "download completed", "update available"
    }

    def __init__(
        self,
        system_control: Optional[SystemControl] = None,
        phone_service: Optional[Any] = None,
        voice_notifier: Optional[Callable[[str], Any]] = None,
        history_path: Optional[Path] = None,
        max_history: int = 200,
        dedup_window_seconds: float = 30.0,
    ) -> None:
        self.system = system_control or SystemControl()
        self.phone_service = phone_service
        self.voice_notifier = voice_notifier
        self.max_history = max_history
        self.dedup_window_seconds = dedup_window_seconds

        data_dir = get_data_dir()
        self.history_path = history_path or (data_dir / "notification_history.json")

        # In-memory history and deduplication tracking
        self._history: List[NotificationItem] = []
        self._recent_hashes: Dict[str, Tuple[float, str]] = {}  # hash -> (timestamp, item_id)

        # Quiet hours configuration
        self.quiet_hours_enabled: bool = False
        self.quiet_hours_start: str = "22:00"  # 24-hr format HH:MM
        self.quiet_hours_end: str = "07:00"

        # Load persisted history if available
        self._load_history()

    # --------------------------------------------------------------------------
    # Priority & Keyword Classification
    # --------------------------------------------------------------------------

    def infer_priority(
        self,
        title: str,
        body: str,
        category: Optional[str] = None,
    ) -> NotificationPriority:
        """Determines urgency level based on text semantics and category."""
        text = f"{title} {body}".lower()
        cat = (category or "").lower()

        if cat in ("security", "emergency") or any(re.search(r"\b" + re.escape(kw) + r"\b", text) for kw in self.CRITICAL_KEYWORDS):
            return NotificationPriority.CRITICAL

        if cat in ("call", "sms", "calendar") or any(re.search(r"\b" + re.escape(kw) + r"\b", text) for kw in self.HIGH_KEYWORDS):
            return NotificationPriority.HIGH

        if cat in ("telemetry", "system_status") or any(re.search(r"\b" + re.escape(kw) + r"\b", text) for kw in self.LOW_KEYWORDS):
            return NotificationPriority.LOW

        return NotificationPriority.NORMAL

    # --------------------------------------------------------------------------
    # Deduplication & Debouncing
    # --------------------------------------------------------------------------

    def _compute_hash(self, source: str, title: str, body: str) -> str:
        """Generates MD5 fingerprint for a notification payload."""
        content = f"{source.strip().lower()}:{title.strip().lower()}:{body.strip().lower()}"
        return hashlib.md5(content.encode("utf-8")).hexdigest()

    def _check_and_update_duplicate(self, source: str, title: str, body: str) -> Optional[NotificationItem]:
        """
        Returns existing NotificationItem if duplicate arrives within cooldown window;
        otherwise records the new hash and returns None.
        """
        now = time.time()
        h = self._compute_hash(source, title, body)

        # Clean expired hashes
        expired = [k for k, (t, _) in self._recent_hashes.items() if (now - t) > self.dedup_window_seconds]
        for k in expired:
            self._recent_hashes.pop(k, None)

        if h in self._recent_hashes:
            prev_time, item_id = self._recent_hashes[h]
            if (now - prev_time) <= self.dedup_window_seconds:
                # Update timestamp and increment repeat count
                self._recent_hashes[h] = (now, item_id)
                for item in self._history:
                    if item.id == item_id:
                        item.repeat_count += 1
                        item.timestamp = now
                        self._save_history()
                        return item

        # New unique event
        return None

    # --------------------------------------------------------------------------
    # Quiet Hours Logic
    # --------------------------------------------------------------------------

    def is_in_quiet_hours(self, now_dt: Optional[datetime] = None) -> bool:
        """
        Evaluates whether the given timestamp falls inside active quiet hours.
        Handles both same-day windows (e.g. 13:00 to 15:00) and overnight spans (e.g. 22:00 to 07:00).
        """
        if not self.quiet_hours_enabled:
            return False

        try:
            sh, sm = map(int, self.quiet_hours_start.split(":"))
            eh, em = map(int, self.quiet_hours_end.split(":"))
            t_start = dtime(sh, sm)
            t_end = dtime(eh, em)
        except Exception:
            return False

        current_time = (now_dt or datetime.now()).time()

        if t_start <= t_end:
            # Same day window (e.g. 09:00 to 17:00)
            return t_start <= current_time < t_end
        else:
            # Overnight window (e.g. 22:00 to 07:00)
            return current_time >= t_start or current_time < t_end

    def set_quiet_hours(
        self,
        enabled: Optional[bool] = None,
        start_time: Optional[str] = None,
        end_time: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Updates quiet hours configuration."""
        if enabled is not None:
            self.quiet_hours_enabled = bool(enabled)

        if start_time:
            if re.match(r"^\d{1,2}:\d{2}$", start_time.strip()):
                self.quiet_hours_start = start_time.strip().zfill(5)

        if end_time:
            if re.match(r"^\d{1,2}:\d{2}$", end_time.strip()):
                self.quiet_hours_end = end_time.strip().zfill(5)

        in_quiet = self.is_in_quiet_hours()
        return {
            "status": "success",
            "quiet_hours_enabled": self.quiet_hours_enabled,
            "start": self.quiet_hours_start,
            "end": self.quiet_hours_end,
            "currently_in_quiet_hours": in_quiet,
        }

    # --------------------------------------------------------------------------
    # Notification Dispatch (Desktop, Android, Voice)
    # --------------------------------------------------------------------------

    async def send_notification(
        self,
        title: str,
        body: str,
        priority: Optional[Union[str, NotificationPriority]] = None,
        target: Optional[Union[str, NotificationTarget]] = None,
        category: str = "general",
        source: str = "astra",
        force_delivery: bool = False,
        announce_voice: bool = False,
        icon: str = "dialog-information",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Dispatches a smart notification across desktop and/or phone,
        handling deduplication, prioritization, and quiet hours.
        """
        if not title and not body:
            return {"status": "error", "message": "Notification requires at least a title or body."}

        title = title or "Astra Notification"
        body = body or ""

        # 1. Resolve Priority
        resolved_priority = (
            NotificationPriority.from_str(priority)
            if priority is not None
            else self.infer_priority(title, body, category)
        )

        # 2. Resolve Target
        resolved_target = (
            NotificationTarget.from_str(target)
            if target is not None
            else NotificationTarget.DESKTOP
        )

        # 3. Deduplication Check
        existing_dup = self._check_and_update_duplicate(source, title, body)
        if existing_dup:
            logger.info("Notification suppressed as duplicate: [%s] %s (count: %d)", title, body, existing_dup.repeat_count)
            return {
                "status": "duplicate_suppressed",
                "id": existing_dup.id,
                "title": title,
                "repeat_count": existing_dup.repeat_count,
                "message": f"Identical notification arrived within {self.dedup_window_seconds}s cooldown.",
            }

        # 4. Quiet Hours Evaluation
        in_quiet = self.is_in_quiet_hours()
        # CRITICAL notifications always bypass quiet hours; others are silenced unless forced
        silenced = in_quiet and not force_delivery and (resolved_priority != NotificationPriority.CRITICAL)

        item = NotificationItem(
            id=uuid.uuid4().hex[:12],
            title=title,
            body=body,
            priority=resolved_priority,
            source=source,
            category=category,
            timestamp=time.time(),
            read=False,
            silenced=silenced,
            announced=False,
            repeat_count=1,
            targets=[resolved_target.value],
            metadata=metadata or {},
        )

        # Register hash in cache
        h = self._compute_hash(source, title, body)
        self._recent_hashes[h] = (item.timestamp, item.id)

        # Record in history
        self._history.insert(0, item)
        if len(self._history) > self.max_history:
            self._history.pop()
        self._save_history()

        # If silenced by quiet hours, record without firing external display/sound
        if silenced:
            logger.info("Notification silenced by Quiet Hours: [%s] %s", title, body)
            return {
                "status": "silenced_by_quiet_hours",
                "id": item.id,
                "title": title,
                "priority": resolved_priority.value,
                "message": f"Saved to history; silenced during quiet hours ({self.quiet_hours_start} - {self.quiet_hours_end}).",
            }

        # 5. Dispatch Targets
        dispatch_results: Dict[str, Any] = {}

        # A. Desktop Dispatch
        if resolved_target in (NotificationTarget.DESKTOP, NotificationTarget.BOTH):
            urgency_map = {
                NotificationPriority.LOW: "low",
                NotificationPriority.NORMAL: "normal",
                NotificationPriority.HIGH: "critical",
                NotificationPriority.CRITICAL: "critical",
            }
            res_desktop = await self.system.send_notification(
                title=title,
                message=body,
                urgency=urgency_map.get(resolved_priority, "normal"),
                icon=icon if resolved_priority != NotificationPriority.CRITICAL else "dialog-warning",
            )
            dispatch_results["desktop"] = res_desktop

        # B. Android Dispatch (via KDE Connect)
        if resolved_target in (NotificationTarget.ANDROID, NotificationTarget.BOTH):
            res_android = await self._dispatch_to_android(title, body)
            dispatch_results["android"] = res_android

        # C. Voice Announcement
        if announce_voice or (resolved_priority == NotificationPriority.CRITICAL):
            announced_ok = await self._announce_voice(title, body)
            item.announced = announced_ok
            dispatch_results["voice"] = {"announced": announced_ok}

        return {
            "status": "success",
            "id": item.id,
            "title": title,
            "priority": resolved_priority.value,
            "target": resolved_target.value,
            "dispatches": dispatch_results,
        }

    async def _dispatch_to_android(self, title: str, body: str) -> Dict[str, Any]:
        """Forwards notification to connected Android phone via KDE Connect."""
        msg = f"{title}\n{body}".strip()
        if self.phone_service and hasattr(self.phone_service, "client"):
            try:
                res = await self.phone_service.client.ping_phone(message=f"Astra: {msg}")
                return res
            except Exception as e:
                logger.warning("Failed to forward notification to Android: %s", e)
                return {"status": "error", "message": str(e)}

        # Direct fallback via kdeconnect-cli check
        import shutil
        cli = shutil.which("kdeconnect-cli")
        if not cli:
            return {"status": "skipped", "message": "KDE Connect CLI not found on system."}

        loop = asyncio.get_running_loop()
        try:
            import subprocess
            proc_res = await loop.run_in_executor(
                None,
                lambda: subprocess.run(
                    [cli, "--ping-msg", f"Astra: {msg}"],
                    capture_output=True,
                    text=True,
                    timeout=4.0,
                    check=False,
                ),
            )
            return {
                "status": "success" if proc_res.returncode == 0 else "error",
                "message": proc_res.stdout.strip() or proc_res.stderr.strip() or "Ping sent",
            }
        except Exception as e:
            return {"status": "error", "message": str(e)}

    async def _announce_voice(self, title: str, body: str) -> bool:
        """Invokes voice announcement callback if configured."""
        if not self.voice_notifier:
            return False
        try:
            speech = f"Notification: {title}. {body}".strip()
            res = self.voice_notifier(speech)
            if hasattr(res, "__await__"):
                await res
            return True
        except Exception as e:
            logger.warning("Voice notification announcement failed: %s", e)
            return False

    # --------------------------------------------------------------------------
    # History & State Querying
    # --------------------------------------------------------------------------

    def list_notifications(
        self,
        limit: int = 20,
        unread_only: bool = False,
        priority: Optional[str] = None,
        category: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Retrieves formatted notifications from history."""
        results: List[Dict[str, Any]] = []
        p_filter = NotificationPriority.from_str(priority) if priority else None
        c_filter = category.lower().strip() if category else None

        for item in self._history:
            if unread_only and item.read:
                continue
            if p_filter and item.priority != p_filter:
                continue
            if c_filter and item.category.lower() != c_filter:
                continue
            results.append(item.to_dict())
            if len(results) >= limit:
                break

        return results

    def mark_as_read(self, notification_id: Optional[str] = None) -> Dict[str, Any]:
        """Marks a specific notification or all notifications as read."""
        if notification_id:
            for item in self._history:
                if item.id == notification_id:
                    item.read = True
                    self._save_history()
                    return {"status": "success", "id": notification_id, "read": True}
            return {"status": "not_found", "message": f"Notification '{notification_id}' not found."}

        # Mark all as read
        count = 0
        for item in self._history:
            if not item.read:
                item.read = True
                count += 1
        self._save_history()
        return {"status": "success", "marked_read_count": count}

    def clear_history(self) -> Dict[str, Any]:
        """Clears all historical notifications."""
        cleared_count = len(self._history)
        self._history.clear()
        self._recent_hashes.clear()
        self._save_history()
        return {"status": "success", "cleared_count": cleared_count}

    def get_status(self) -> Dict[str, Any]:
        """Returns overview of notification service status."""
        total = len(self._history)
        unread = sum(1 for it in self._history if not it.read)
        silenced = sum(1 for it in self._history if it.silenced)
        return {
            "status": "active",
            "total_notifications": total,
            "unread_count": unread,
            "silenced_count": silenced,
            "quiet_hours_enabled": self.quiet_hours_enabled,
            "quiet_hours_start": self.quiet_hours_start,
            "quiet_hours_end": self.quiet_hours_end,
            "currently_in_quiet_hours": self.is_in_quiet_hours(),
            "latest_notification": self._history[0].to_dict() if self._history else None,
        }

    # --------------------------------------------------------------------------
    # Persistence
    # --------------------------------------------------------------------------

    def _save_history(self) -> None:
        """Serializes notifications to JSON file."""
        try:
            self.history_path.parent.mkdir(parents=True, exist_ok=True)
            data = [item.to_dict() for item in self._history]
            self.history_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        except Exception as e:
            logger.debug("Failed saving notification history to %s: %s", self.history_path, e)

    def _load_history(self) -> None:
        """Loads notifications from JSON file."""
        if not self.history_path.exists():
            return
        try:
            raw = self.history_path.read_text(encoding="utf-8")
            data = json.loads(raw)
            if isinstance(data, list):
                self._history = [NotificationItem.from_dict(d) for d in data if isinstance(d, dict)]
        except Exception as e:
            logger.debug("Failed loading notification history from %s: %s", self.history_path, e)
