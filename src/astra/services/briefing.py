"""
Daily Briefing Aggregator and Scheduler for Astra 2.0.

Aggregates:
- Today's calendar schedule & upcoming events (Google Calendar)
- Important unread emails (Gmail)
- Pending tasks, to-dos & habit progress (NixiService)
- Unread high/critical notifications (SmartNotificationManager)
- Hardware telemetry & battery state (SystemControl)
- Active desktop workspace & media status (DesktopManager)
- User profile & focus context (MemoryService)

Produces structured data, markdown presentation, and conversational spoken summaries.
Supports both on-demand retrieval and background scheduled execution.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
import logging
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger("astra.services.briefing")


class DailyBriefingService:
    """
    Coordinates multi-source intelligence gathering to produce
    comprehensive daily briefings for the user.
    """

    def __init__(
        self,
        calendar_service: Optional[Any] = None,
        gmail_service: Optional[Any] = None,
        nixi_service: Optional[Any] = None,
        notification_manager: Optional[Any] = None,
        system_control: Optional[Any] = None,
        desktop_manager: Optional[Any] = None,
        memory_service: Optional[Any] = None,
        voice_pipeline: Optional[Any] = None,
    ) -> None:
        self.calendar = calendar_service
        self.gmail = gmail_service
        self.nixi = nixi_service
        self.notifications = notification_manager
        self.system = system_control
        self.desktop = desktop_manager
        self.memory = memory_service
        self.voice = voice_pipeline

        # Scheduler state
        self.schedule_enabled: bool = False
        self.scheduled_time: str = "08:30"  # 24-hr format HH:MM
        self.auto_announce: bool = False
        self._scheduler_task: Optional[asyncio.Task[None]] = None
        self._last_run_date: Optional[str] = None

    # --------------------------------------------------------------------------
    # Intelligence Compilation
    # --------------------------------------------------------------------------

    async def compile_briefing(self) -> Dict[str, Any]:
        """
        Gathers real-time intelligence across all integrated subsystems.
        Returns a rich structured dictionary.
        """
        now = datetime.now()
        date_str = now.strftime("%A, %B %d, %Y")
        time_str = now.strftime("%I:%M %p")

        # 1. Greeting & User identity
        user_name = "Kartik"
        if self.memory:
            try:
                prof = await self.memory.get_profile()
                if prof and prof.get("name"):
                    user_name = prof["name"]
            except Exception as e:
                logger.debug("Failed fetching user profile from memory: %s", e)

        hour = now.hour
        if 5 <= hour < 12:
            greeting = f"Good morning, {user_name}!"
        elif 12 <= hour < 17:
            greeting = f"Good afternoon, {user_name}!"
        elif 17 <= hour < 22:
            greeting = f"Good evening, {user_name}!"
        else:
            greeting = f"Hello {user_name}."

        # 2. Calendar Schedule
        cal_data = await self._gather_calendar()

        # 3. Gmail Unread Messages
        email_data = await self._gather_email()

        # 4. Tasks & Productivity (Nixi)
        task_data = self._gather_tasks()

        # 5. Unread / High Priority Notifications
        notif_data = self._gather_notifications()

        # 6. System & Hardware Telemetry
        sys_data = await self._gather_system()

        # 7. Desktop & Media State
        desk_data = await self._gather_desktop()

        raw_data = {
            "greeting": greeting,
            "user_name": user_name,
            "date": date_str,
            "time": time_str,
            "calendar": cal_data,
            "email": email_data,
            "tasks": task_data,
            "notifications": notif_data,
            "system": sys_data,
            "desktop": desk_data,
        }

        # Generate representations
        markdown_text = self._format_markdown(raw_data)
        spoken_text = self._format_spoken(raw_data)

        return {
            "status": "success",
            "greeting": greeting,
            "date": date_str,
            "time": time_str,
            "data": raw_data,
            "markdown": markdown_text,
            "spoken": spoken_text,
        }

    # --------------------------------------------------------------------------
    # Subsystem Data Collectors
    # --------------------------------------------------------------------------

    async def _gather_calendar(self) -> Dict[str, Any]:
        """Gathers schedule from CalendarService."""
        if not self.calendar:
            return {"status": "unavailable", "events": [], "count": 0, "summary": "Calendar integration not initialized."}
        try:
            res = await self.calendar.get_today_schedule()
            if res.get("status") == "unauthenticated":
                return {"status": "unauthenticated", "events": [], "count": 0, "summary": "Google Calendar not connected."}
            events = res.get("events", [])
            return {
                "status": "success",
                "count": len(events),
                "events": events,
                "summary": res.get("summary") or f"{len(events)} event(s) scheduled for today.",
            }
        except Exception as e:
            logger.debug("Error retrieving calendar in briefing: %s", e)
            return {"status": "error", "events": [], "count": 0, "summary": f"Could not fetch calendar: {e}"}

    async def _gather_email(self) -> Dict[str, Any]:
        """Gathers unread mail from GmailService."""
        if not self.gmail:
            return {"status": "unavailable", "unread_count": 0, "messages": [], "summary": "Gmail integration not initialized."}
        try:
            res = await self.gmail.list_unread(limit=5)
            if res.get("status") == "unauthenticated":
                return {"status": "unauthenticated", "unread_count": 0, "messages": [], "summary": "Gmail not connected."}
            messages = res.get("messages", [])
            count = res.get("count", len(messages))
            return {
                "status": "success",
                "unread_count": count,
                "messages": messages,
                "summary": f"{count} unread email(s)." if count > 0 else "Inbox is clear.",
            }
        except Exception as e:
            logger.debug("Error retrieving emails in briefing: %s", e)
            return {"status": "error", "unread_count": 0, "messages": [], "summary": f"Could not fetch email: {e}"}

    def _gather_tasks(self) -> Dict[str, Any]:
        """Gathers pending to-dos and water progress from NixiService."""
        if not self.nixi:
            return {"pending_count": 0, "todos": [], "water": {}, "summary": "No active tasks recorded."}
        try:
            all_todos = self.nixi.get_todos()
            pending = [t for t in all_todos if not t.get("completed", False)]
            water = self.nixi.get_water()
            return {
                "pending_count": len(pending),
                "todos": pending[:5],
                "water": water,
                "summary": f"{len(pending)} pending to-do item(s).",
            }
        except Exception as e:
            logger.debug("Error retrieving tasks in briefing: %s", e)
            return {"pending_count": 0, "todos": [], "water": {}, "summary": "Tasks unavailable."}

    def _gather_notifications(self) -> Dict[str, Any]:
        """Gathers unread high/critical alerts from SmartNotificationManager."""
        if not self.notifications:
            return {"unread_count": 0, "items": [], "summary": "No unread alerts."}
        try:
            items = self.notifications.list_notifications(limit=5, unread_only=True)
            high_crit = [it for it in items if it.get("priority") in ("high", "critical")]
            return {
                "unread_count": len(items),
                "items": items,
                "high_priority_count": len(high_crit),
                "summary": f"{len(items)} unread notification(s) ({len(high_crit)} urgent)." if items else "No unread notifications.",
            }
        except Exception as e:
            logger.debug("Error retrieving notifications in briefing: %s", e)
            return {"unread_count": 0, "items": [], "summary": "Notifications unavailable."}

    async def _gather_system(self) -> Dict[str, Any]:
        """Gathers hardware telemetry from SystemControl."""
        if not self.system:
            return {"status": "unknown", "summary": "System telemetry unavailable."}
        try:
            stats = self.system.get_system_stats()
            vol = await self.system.get_volume()
            battery = stats.get("battery") or {}
            bat_pct = battery.get("percent")
            plugged = battery.get("power_plugged")
            bat_str = f"{bat_pct}%{' (Charging)' if plugged else ''}" if bat_pct is not None else "AC Power"

            return {
                "cpu_percent": stats.get("cpu_percent", 0),
                "memory_percent": stats.get("memory", {}).get("percent", 0),
                "battery": bat_str,
                "uptime": stats.get("uptime", "Unknown"),
                "volume": f"{vol.get('volume_percent', 0)}%",
                "summary": f"Battery: {bat_str} | CPU: {stats.get('cpu_percent', 0)}% | RAM: {stats.get('memory', {}).get('percent', 0)}%",
            }
        except Exception as e:
            logger.debug("Error retrieving system stats in briefing: %s", e)
            return {"status": "error", "summary": "System telemetry unavailable."}

    async def _gather_desktop(self) -> Dict[str, Any]:
        """Gathers active window and media state from DesktopManager."""
        if not self.desktop:
            return {"summary": "Desktop info unavailable."}
        try:
            glance = await self.desktop.get_desktop_glance()
            active_win = glance.get("active_window")
            win_name = active_win.get("title") or active_win.get("class") if active_win else None
            media = glance.get("media") or {}
            now_playing = f"Playing '{media.get('title')}' by {media.get('artist')}" if media.get("playback_status") == "Playing" else None
            return {
                "active_window": win_name,
                "workspace": glance.get("active_workspace", {}).get("name", "1"),
                "now_playing": now_playing,
            }
        except Exception as e:
            logger.debug("Error retrieving desktop glance in briefing: %s", e)
            return {"summary": "Desktop info unavailable."}

    # --------------------------------------------------------------------------
    # Output Formatters
    # --------------------------------------------------------------------------

    def _format_markdown(self, d: Dict[str, Any]) -> str:
        """Formats aggregated briefing into a beautiful Markdown document."""
        lines = [
            f"# 🌅 {d['greeting']}",
            f"**{d['date']}** • *{d['time']}*",
            "",
            "---",
            "### 📅 Today's Schedule",
        ]

        cal = d["calendar"]
        if cal.get("count", 0) > 0:
            for ev in cal["events"]:
                start = ev.get("start", {}).get("dateTime") or ev.get("start", {}).get("date") or "All day"
                lines.append(f"- **{ev.get('summary', 'Untitled Event')}** ({start})")
        else:
            lines.append(f"_{cal.get('summary', 'No events scheduled.')}_")

        lines.extend([
            "",
            "### ✉️ Inbox Glance",
        ])
        mail = d["email"]
        if mail.get("unread_count", 0) > 0:
            lines.append(f"**{mail['unread_count']} unread email(s):**")
            for msg in mail.get("messages", [])[:3]:
                sender = msg.get("from", "Unknown")
                subj = msg.get("subject", "No subject")
                lines.append(f"- *{sender}*: {subj}")
        else:
            lines.append(f"_{mail.get('summary', 'Inbox is clear.')}_")

        lines.extend([
            "",
            "### 📋 Tasks & Priorities",
        ])
        tasks = d["tasks"]
        if tasks.get("pending_count", 0) > 0:
            lines.append(f"**{tasks['pending_count']} pending task(s):**")
            for t in tasks.get("todos", []):
                lines.append(f"- [ ] {t.get('title', 'Task')}")
        else:
            lines.append("_No pending to-do items. You're all caught up!_")

        water = tasks.get("water", {})
        if water.get("count") is not None:
            lines.append(f"\n💧 **Water Intake:** {water.get('count', 0)} / {water.get('goal', 8)} glasses")

        lines.extend([
            "",
            "### 🔔 Notifications",
        ])
        notifs = d["notifications"]
        if notifs.get("unread_count", 0) > 0:
            for it in notifs.get("items", [])[:3]:
                prio_tag = f"[{it.get('priority', 'normal').upper()}]"
                lines.append(f"- {prio_tag} **{it.get('title')}**: {it.get('body')}")
        else:
            lines.append("_No unread notifications._")

        lines.extend([
            "",
            "### 💻 System & Telemetry",
            f"- {d['system'].get('summary', 'System operational.')}",
        ] )
        desk = d["desktop"]
        if desk.get("now_playing"):
            lines.append(f"- 🎵 **Media:** {desk['now_playing']}")

        return "\n".join(lines)

    def _format_spoken(self, d: Dict[str, Any]) -> str:
        """Formats aggregated briefing into conversational natural speech for voice delivery."""
        parts = [d["greeting"], f"Here is your briefing for {d['date']}."]

        # Calendar
        cal = d["calendar"]
        if cal.get("count", 0) > 0:
            parts.append(f"You have {cal['count']} event scheduled today: {cal['events'][0].get('summary', 'Event')}.")
        else:
            parts.append("Your calendar is clear for today.")

        # Mail
        mail = d["email"]
        if mail.get("unread_count", 0) > 0:
            parts.append(f"You have {mail['unread_count']} unread email in your inbox.")

        # Tasks
        tasks = d["tasks"]
        if tasks.get("pending_count", 0) > 0:
            top_task = tasks["todos"][0].get("title")
            parts.append(f"You have {tasks['pending_count']} pending tasks. Top on your list is: {top_task}.")

        # Urgent notifications
        notifs = d["notifications"]
        if notifs.get("high_priority_count", 0) > 0:
            parts.append(f"You also have {notifs['high_priority_count']} urgent notification waiting for your attention.")

        # Battery / System
        sys_info = d["system"]
        if "Battery:" in sys_info.get("summary", ""):
            parts.append(f"System status: {sys_info['battery']}.")

        parts.append("Have a productive day!")
        return " ".join(parts)

    # --------------------------------------------------------------------------
    # Scheduled Briefings
    # --------------------------------------------------------------------------

    def set_schedule(
        self,
        enabled: Optional[bool] = None,
        schedule_time: Optional[str] = None,
        auto_announce: Optional[bool] = None,
    ) -> Dict[str, Any]:
        """Configures recurring daily briefing schedule."""
        if enabled is not None:
            self.schedule_enabled = bool(enabled)
        if schedule_time:
            self.scheduled_time = schedule_time.strip().zfill(5)
        if auto_announce is not None:
            self.auto_announce = bool(auto_announce)

        if self.schedule_enabled:
            self._start_scheduler_task()
        else:
            self._stop_scheduler_task()

        return self.get_schedule_status()

    def get_schedule_status(self) -> Dict[str, Any]:
        """Returns current scheduler configuration and state."""
        return {
            "schedule_enabled": self.schedule_enabled,
            "scheduled_time": self.scheduled_time,
            "auto_announce": self.auto_announce,
            "is_running": self._scheduler_task is not None and not self._scheduler_task.done(),
            "last_run_date": self._last_run_date,
        }

    def _start_scheduler_task(self) -> None:
        """Starts asynchronous background polling loop for scheduled trigger."""
        if self._scheduler_task and not self._scheduler_task.done():
            return
        try:
            loop = asyncio.get_running_loop()
            self._scheduler_task = loop.create_task(self._scheduler_loop())
            logger.info("Started Daily Briefing scheduler task for %s", self.scheduled_time)
        except RuntimeError:
            logger.debug("No active event loop running; scheduled task will attach when loop boots.")

    def _stop_scheduler_task(self) -> None:
        """Stops background scheduler loop."""
        if self._scheduler_task and not self._scheduler_task.done():
            self._scheduler_task.cancel()
            self._scheduler_task = None
            logger.info("Stopped Daily Briefing scheduler task.")

    async def _scheduler_loop(self) -> None:
        """Runs periodic checks to trigger daily briefing at configured time."""
        while self.schedule_enabled:
            try:
                now = datetime.now()
                current_hm = now.strftime("%H:%M")
                current_date = now.strftime("%Y-%m-%d")

                if current_hm == self.scheduled_time and self._last_run_date != current_date:
                    self._last_run_date = current_date
                    logger.info("Triggering scheduled daily briefing for %s...", current_date)
                    briefing = await self.compile_briefing()

                    # 1. Post to Smart Notifications
                    if self.notifications:
                        await self.notifications.send_notification(
                            title="Daily Briefing",
                            body=briefing["spoken"],
                            priority="normal",
                            category="briefing",
                            target="desktop",
                        )

                    # 2. Spoken announcement if enabled
                    if self.auto_announce and self.voice:
                        try:
                            if hasattr(self.voice, "speak"):
                                await self.voice.speak(briefing["spoken"])
                        except Exception as sp_err:
                            logger.warning("Failed announcing scheduled briefing: %s", sp_err)

                # Sleep 30 seconds before next check
                await asyncio.sleep(30.0)
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error("Error in daily briefing scheduler loop: %s", e)
                await asyncio.sleep(30.0)
