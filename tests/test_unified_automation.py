"""
Unified Automation, Cross-Capability Integration & Optimization Tests for Astra 2.0 (Phase 8).

Validates end-to-end scenarios across all seven new capabilities:
1. Full Desktop Control (Hyprland Wayland IPC, volume, brightness, telemetry)
2. Media Control (MPRIS v2 D-Bus client, playback, track info)
3. Persistent Personal Memory (5-tier SQLite hybrid FTS5 + vector decay, notes)
4. File Intelligence (Safe search, sensitive path blocking, TXT/MD/DOCX/PDF parsing)
5. Smart Notifications (Priority classification, deduplication, quiet hours, Android sync)
6. Daily Briefing (Multi-source aggregation, markdown & spoken synthesis, scheduler)
7. Web Research (DuckDuckGo search, HTML extraction, source citations, note persistence)
"""

import asyncio
from datetime import datetime
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, MagicMock, PropertyMock, patch

from astra.actuators.registry import ActuatorRegistry
from astra.brain.reasoning import ReasoningEngine
from astra.brain.tools.schemas import TOOL_INPUT_MODELS, TOOL_SECURITY_TIERS, get_tool_security_tier
from astra.desktop.file_intelligence import FileIntelligence
from astra.desktop.hyprland_ipc import HyprlandIPC
from astra.desktop.manager import DesktopManager
from astra.desktop.mpris import MPRISClient
from astra.desktop.notifications import NotificationPriority, SmartNotificationManager
from astra.desktop.system_control import SystemControl
from astra.memory.service import MemoryService
from astra.research.providers import BaseSearchProvider, SearchResult
from astra.research.service import WebResearchService
from astra.security.emergency_stop import EmergencyStopManager
from astra.security.gateway import SecurityGateway
from astra.services.briefing import DailyBriefingService
from astra.services.nixi_service import NixiService


class TestUnifiedCrossCapabilityAutomation(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp.name)

        # 1. Memory Service (Isolated DB)
        self.db_path = self.tmp_path / "unified_test.db"
        self.memory = MemoryService(db_path=self.db_path)
        await self.memory.initialize()

        # 2. Security Gateway & Emergency Stop
        self.mock_bus = MagicMock()
        self.gateway = SecurityGateway()
        self.emergency = EmergencyStopManager(event_bus=self.mock_bus, gateway=self.gateway)

        # 3. Desktop Subsystems
        self.mock_hyprland = MagicMock(spec=HyprlandIPC)
        self.mock_hyprland.get_active_window = AsyncMock(return_value={"title": "Astra IDE", "class": "antigravity", "workspace_name": "1"})
        self.mock_hyprland.get_active_workspace = AsyncMock(return_value={"id": 1, "name": "1"})
        self.mock_hyprland.list_windows = AsyncMock(return_value=[{"title": "Zen Browser", "class": "zen", "workspace_name": "2"}])
        self.mock_hyprland.list_workspaces = AsyncMock(return_value=[{"id": 1, "name": "1"}, {"id": 2, "name": "2"}])

        self.mock_system = MagicMock(spec=SystemControl)
        self.mock_system.get_volume = AsyncMock(return_value={"volume_percent": 55, "is_muted": False})
        self.mock_system.get_brightness = AsyncMock(return_value={"brightness_percent": 75})
        self.mock_system.get_system_stats = MagicMock(return_value={
            "cpu_percent": 12.0,
            "memory": {"percent": 35.0},
            "battery": {"percent": 90, "power_plugged": True},
            "uptime": "2 days, 1 hour",
        })
        self.mock_system.send_notification = AsyncMock(return_value={"status": "success", "title": "Test"})

        self.mock_mpris = MagicMock(spec=MPRISClient)
        self.mock_mpris.get_current_track = AsyncMock(return_value={
            "player": "zen",
            "playback_status": "Playing",
            "title": "Ambient Coding Waves",
            "artist": "Synthwave Collective",
        })

        self.desktop_manager = DesktopManager(
            hyprland=self.mock_hyprland,
            system=self.mock_system,
            mpris=self.mock_mpris,
        )

        # 4. Smart Notifications
        self.notif_manager = SmartNotificationManager(
            system_control=self.mock_system,
            history_path=self.tmp_path / "notifs.json",
            dedup_window_seconds=15.0,
        )

        # 5. File Intelligence
        self.file_intel = FileIntelligence(default_search_roots=[self.tmp_path])
        # Create sample user files
        (self.tmp_path / "project_roadmap.md").write_text("# Astra Roadmap\nPhase 8 is in progress.", encoding="utf-8")
        (self.tmp_path / "notes.txt").write_text("Remember to test Pipewire and MPRIS.", encoding="utf-8")
        (self.tmp_path / ".env").write_text("SECRET_KEY=leak_attempt", encoding="utf-8")

        # 6. Web Research Service
        class MockUnifiedSearchProvider(BaseSearchProvider):
            async def search(self, query: str, max_results: int = 5):
                return [
                    SearchResult(
                        title="Arch Linux PipeWire Guide",
                        url="https://wiki.archlinux.org/pipewire",
                        snippet="PipeWire is a low-latency multimedia framework for Linux.",
                        source="mock",
                    )
                ]

        self.research_service = WebResearchService(
            search_provider=MockUnifiedSearchProvider(),
            memory_service=self.memory,
        )

        # 7. Daily Briefing Service
        self.briefing_service = DailyBriefingService(
            calendar_service=None,
            gmail_service=None,
            nixi_service=None,
            notification_manager=self.notif_manager,
            system_control=self.mock_system,
            desktop_manager=self.desktop_manager,
            memory_service=self.memory,
        )

        # 8. Unified Actuator Registry
        self.registry = ActuatorRegistry(
            emergency_stop=self.emergency,
            briefing_service=self.briefing_service,
            research_service=self.research_service,
        )
        self.registry.notification.manager = self.notif_manager
        self.registry.filesystem.intelligence = self.file_intel

        # 9. Reasoning Engine
        self.mock_llm = MagicMock()
        self.reasoning = ReasoningEngine(
            llm_provider=self.mock_llm,
            memory_service=self.memory,
            security_gateway=self.gateway,
        )
        self.registry.register_all_with_engine(self.reasoning)

    async def asyncTearDown(self):
        self.tmp.cleanup()

    async def test_scenario_research_and_memory_persistence_chain(self):
        """
        Scenario 1: Agent researches a topic, produces verifiable citations,
        persists the research into personal memory notes, and retrieves it.
        """
        with patch("astra.research.service.fetch_webpage", new_callable=AsyncMock) as mock_fetch:
            mock_fetch.return_value = {
                "status": "success",
                "title": "PipeWire Multimedia Guide",
                "content": "PipeWire handles audio, video streams, and screen capture on Wayland.",
                "url": "https://wiki.archlinux.org/pipewire",
            }

            # 1. Execute research action via Actuator Registry
            res = await self.registry.get_executor("web_research")(
                "web_research",
                {"action": "research", "query": "Linux PipeWire architecture", "max_sources": 1, "save_to_memory": True},
            )
            self.assertEqual(res["status"], "success")
            self.assertEqual(len(res["citations"]), 1)
            self.assertEqual(res["citations"][0]["url"], "https://wiki.archlinux.org/pipewire")
            self.assertTrue(res["saved_to_memory"])

            # 2. Verify note exists in persistent memory notes tier
            notes = await self.memory.search_notes("PipeWire")
            self.assertGreaterEqual(len(notes), 1)
            self.assertIn("PipeWire", notes[0].content)
            self.assertIn("https://wiki.archlinux.org/pipewire", notes[0].content)

    async def test_scenario_file_intelligence_and_notification_chain(self):
        """
        Scenario 2: Agent locates project documents, reads them, checks metadata,
        blocks sensitive credentials, and dispatches smart alerts.
        """
        # 1. Find roadmap file
        res_search = await self.registry.get_executor("file_search")(
            "file_search", {"query": "roadmap", "extension": ".md"}
        )
        self.assertEqual(res_search["status"], "success")
        self.assertGreaterEqual(res_search["count"], 1)
        found_path = res_search["files"][0]["path"]

        # 2. Read document
        res_read = await self.registry.get_executor("document_read")(
            "document_read", {"path": found_path}
        )
        self.assertEqual(res_read["status"], "success")
        self.assertIn("Phase 8 is in progress", res_read["content"])

        # 3. Check metadata
        res_meta = await self.registry.get_executor("file_metadata")(
            "file_metadata", {"path": found_path}
        )
        self.assertEqual(res_meta["status"], "success")
        self.assertEqual(res_meta["extension"], ".md")

        # 4. Verify sensitive .env file is strictly blocked
        res_env = await self.registry.get_executor("document_read")(
            "document_read", {"path": str(self.tmp_path / ".env")}
        )
        self.assertEqual(res_env["status"], "error")
        self.assertIn("Access denied", res_env.get("message", ""))

        # 5. Dispatch smart notification regarding completed file review
        res_notif = await self.registry.get_executor("notification_control")(
            "notification_control",
            {"action": "send", "title": "Roadmap Audited", "body": "Verified Phase 8 status", "priority": "normal"},
        )
        self.assertEqual(res_notif["status"], "success")
        self.mock_system.send_notification.assert_called_once()

    async def test_scenario_desktop_and_media_control_chain(self):
        """
        Scenario 3: Agent executes desktop telemetry, inspects active window,
        and controls MPRIS media playback.
        """
        # 1. Desktop glance
        glance = await self.desktop_manager.get_desktop_glance()
        self.assertEqual(glance["status"], "success")
        self.assertEqual(glance["active_window"]["class"], "antigravity")
        self.assertEqual(glance["media"]["title"], "Ambient Coding Waves")

        # 2. Media pause action
        with patch.object(MPRISClient, "is_available", new_callable=PropertyMock, return_value=True):
            with patch.object(self.registry.system.mpris, "pause", new_callable=AsyncMock) as mock_pause:
                mock_pause.return_value = {"status": "success", "action": "pause"}
                res_pause = await self.registry.get_executor("linux_media_control")(
                    "linux_media_control", {"action": "pause"}
                )
                self.assertEqual(res_pause["status"], "success")
                mock_pause.assert_called_once()

    async def test_scenario_daily_briefing_aggregation(self):
        """
        Scenario 4: Agent gathers multi-subsystem intelligence into a daily briefing,
        generating both Markdown and conversational spoken formats.
        """
        # Save a fact into profile memory first
        await self.memory.remember_fact(category="profile", key="name", content="Kartik")

        # Send an unread high-priority notification to ensure it appears in the briefing
        await self.notif_manager.send_notification(
            title="Database Backup",
            body="Integrity verified",
            priority="high",
        )

        res = await self.registry.get_executor("briefing_control")(
            "briefing_control", {"action": "generate", "format": "markdown"}
        )
        self.assertEqual(res["status"], "success")
        self.assertIn("Kartik", res["summary"])
        self.assertIn("Database Backup", res["summary"])
        self.assertIn("Ambient Coding Waves", res["summary"])
        self.assertIn("Battery:", res["summary"])

    def test_security_tiers_and_tool_schemas_integrity(self):
        """
        Scenario 5: Enforces security integrity across all registered tools,
        verifying that non-destructive tools are Tier 0 and destructive actions escalate.
        """
        # All 7 new capabilities must have input models and defined tiers
        new_tools = [
            "hyprland_control",
            "linux_media_control",
            "memory_manage",
            "file_search",
            "document_read",
            "file_metadata",
            "notification_control",
            "briefing_control",
            "web_research",
        ]
        for tool in new_tools:
            self.assertIn(tool, TOOL_INPUT_MODELS, f"Missing Pydantic schema for {tool}")
            self.assertIn(tool, TOOL_SECURITY_TIERS, f"Missing security tier for {tool}")
            self.assertEqual(TOOL_SECURITY_TIERS[tool], 0, f"Expected Tier 0 for read/control tool {tool}")

        # Destructive operations must remain strictly Tier 2
        self.assertEqual(TOOL_SECURITY_TIERS["terminal_execute"], 2)
        self.assertEqual(TOOL_SECURITY_TIERS["filesystem_delete"], 2)
        self.assertEqual(get_tool_security_tier("phone_control", {"action": "send_sms"}), 2)
        self.assertEqual(get_tool_security_tier("phone_control", {"action": "initiate_call"}), 2)
        self.assertEqual(get_tool_security_tier("git_control", {"action": "push"}), 2)

    def test_reasoning_engine_tool_selection_optimization(self):
        """
        Verifies that tool pruning in select_tools_for_turn prevents token bloat
        by dynamically selecting only the required tool schemas.
        """
        # Query matching web_research
        tools_research = self.reasoning.select_tools_for_turn("search the web for Linux BPF schedulers")
        self.assertIsNotNone(tools_research)
        tool_names = [t["function"]["name"] for t in tools_research]
        self.assertIn("web_research", tool_names)
        self.assertNotIn("git_control", tool_names)
        self.assertNotIn("phone_control", tool_names)

        # Query matching daily briefing
        tools_briefing = self.reasoning.select_tools_for_turn("what does my morning briefing look like?")
        self.assertIsNotNone(tools_briefing)
        tool_names = [t["function"]["name"] for t in tools_briefing]
        self.assertIn("briefing_control", tool_names)

        # Purely conversational query -> None (zero tool injection overhead)
        tools_chat = self.reasoning.select_tools_for_turn("Hello Astra, how are you today?")
        self.assertIsNone(tools_chat)


if __name__ == "__main__":
    unittest.main()
