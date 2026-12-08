"""
Autonomous Multi-Step AI Reasoning Engine for Astra 2.0.

Integrates:
- BaseLLMProvider tool-calling conversational loop
- Deterministic Security Gateway inspection & challenge suspension
- MemoryService contextual grounding
- Immutable audit logging
"""

from __future__ import annotations

from datetime import datetime
import json
import logging
import time
from typing import Any, AsyncGenerator, Callable, Dict, List, Optional

from astra.brain.providers.base import BaseLLMProvider, ToolCall
from astra.brain.tool_calls import (
    parse_textual_tool_calls,
    repair_tool_arguments,
    strip_tool_markup,
)
from astra.brain.tools.schemas import get_openai_tool_definitions
from astra.config.xdg import get_data_dir
from astra.memory.service import MemoryService
from astra.security.audit import AuditLogger
from astra.security.gateway import SecurityGateway

logger = logging.getLogger("astra.brain.reasoning")

# Type for registered tool executors
ToolExecutor = Callable[[str, Dict[str, Any]], Any]


class ReasoningEngine:
    """
    Core AI reasoning orchestrator driving autonomous multi-step tool execution
    governed strictly by the Security Gateway.
    """

    def __init__(
        self,
        llm_provider: BaseLLMProvider,
        security_gateway: SecurityGateway,
        memory_service: Optional[MemoryService] = None,
        audit_logger: Optional[AuditLogger] = None,
        fallback_provider: Optional[BaseLLMProvider] = None,
        screen_engine: Optional[Any] = None,
    ):
        self.provider = llm_provider
        self.gateway = security_gateway
        self.memory = memory_service
        self.audit = audit_logger
        self.fallback_provider = fallback_provider
        self.screen_engine = screen_engine
        self._primary_cooldown_until: float = 0.0
        self._tool_executors: Dict[str, ToolExecutor] = {}
        self.register_tool_executor("memory_manage", self._handle_memory_manage)
        self.register_tool_executor("screen_inspect", self._handle_screen_inspect)

        # Persistent multi-turn conversation memory
        self.history_file = get_data_dir() / "chat_history.json"
        self.conversation_history: List[Dict[str, str]] = self._load_conversation_history()

    def _load_conversation_history(self) -> List[Dict[str, str]]:
        """Loads persistent rolling multi-turn conversation history from disk."""
        if self.history_file.exists():
            try:
                data = json.loads(self.history_file.read_text(encoding="utf-8"))
                if isinstance(data, list):
                    return data[-50:]
            except Exception as e:
                logger.warning("Could not read chat history: %s", e)
        return []

    def _save_conversation_history(self) -> None:
        """Saves persistent rolling multi-turn conversation history to disk."""
        try:
            self.history_file.parent.mkdir(parents=True, exist_ok=True)
            self.history_file.write_text(
                json.dumps(self.conversation_history[-50:], indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
        except Exception as e:
            logger.warning("Could not save chat history: %s", e)

    def add_turn(self, user_msg: str, assistant_msg: str) -> None:
        """Appends a completed user-assistant exchange to conversation history."""
        user_clean = user_msg.strip() if user_msg else ""
        asst_clean = assistant_msg.strip() if assistant_msg else ""
        if user_clean:
            self.conversation_history.append({"role": "user", "content": user_clean})
        if asst_clean:
            self.conversation_history.append({"role": "assistant", "content": asst_clean})
        if len(self.conversation_history) > 50:
            self.conversation_history = self.conversation_history[-50:]
        self._save_conversation_history()

    def get_recent_history(self, limit: int = 6) -> List[Dict[str, str]]:
        """Returns the most recent N messages from conversation history, compacting large outputs to preserve TPM budget."""
        history = []
        for msg in self.conversation_history[-limit:]:
            content = msg.get("content", "")
            if len(content) > 350 and msg.get("role") == "assistant":
                content = content[:350] + "..."
            history.append({"role": msg.get("role", "user"), "content": content})
        return history

    def clear_history(self) -> None:
        """Clears all conversation history from memory and disk."""
        self.conversation_history.clear()
        self._save_conversation_history()

    async def _handle_screen_inspect(self, tool_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Handles capturing and OCR inspecting the active screen."""
        if not self.screen_engine:
            return {"status": "error", "message": "Screen capture engine not connected."}

        action = arguments.get("action", "inspect_screen")
        if action == "inspect_screen":
            rec = await self.screen_engine.process_screen_change(
                window_class="active_inspection",
                window_title="Active Desktop",
                force_ocr=True,
            )
            text = rec.extracted_text or "No text recognized on screen."
            return {
                "status": "success",
                "window_class": rec.window_class,
                "screen_text": text[:2000],
                "is_sensitive": rec.is_sensitive,
            }
        elif action == "read_recent_ocr":
            text = self.screen_engine.get_recent_context_text(max_items=3)
            return {"status": "success", "screen_text": text}
        elif action == "get_active_window":
            latest = self.screen_engine.get_latest_context()
            if latest:
                return {"status": "success", "window_class": latest.window_class, "text_preview": latest.extracted_text[:200]}
            return {"status": "success", "window_class": "unknown", "text_preview": "No window tracked yet."}

        return {"status": "error", "message": f"Unknown screen action: {action}"}

    async def _handle_memory_manage(self, tool_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Handles remembering, recalling, updating, deleting, or searching persistent user memories and notes."""
        if not self.memory:
            return {"status": "error", "message": "Memory service is not connected."}

        action = str(arguments.get("action") or "remember").lower().strip()
        key = (arguments.get("key") or "").strip()
        content = (arguments.get("content") or "").strip()
        explicit_cat = arguments.get("category")
        category = str(explicit_cat or "long_term").strip()

        # 1. Save note
        if action in ("save_note", "add_note"):
            title = key or content[:30].strip() or "Untitled Note"
            note_content = content or key
            fact = await self.memory.save_note(title=title, content=note_content)
            return {
                "status": "success",
                "action": "save_note",
                "message": f"Successfully saved note: '{title}'",
                "note_id": fact.id,
                "title": title,
                "summary": f"Note '{title}' saved to permanent memory.",
            }

        # 2. Search notes
        elif action in ("search_notes", "find_notes"):
            query = content or key or ""
            notes = await self.memory.search_notes(query=query, limit=5)
            formatted = [n.to_dict() for n in notes]
            summary = f"Found {len(formatted)} note(s) matching '{query}'." if formatted else f"No notes found matching '{query}'."
            return {
                "status": "success",
                "action": "search_notes",
                "count": len(formatted),
                "notes": formatted,
                "summary": summary,
            }

        # 3. List notes
        elif action in ("list_notes", "notes"):
            notes_list = await self.memory.list_notes(limit=10)
            summary = f"Found {len(notes_list)} note(s)." if notes_list else "You have no saved notes."
            return {
                "status": "success",
                "action": "list_notes",
                "count": len(notes_list),
                "notes": notes_list,
                "summary": summary,
            }

        # 4. Remember / Save general memory
        elif action in ("remember", "save"):
            if not key and content:
                import re
                key = re.sub(r"[^a-zA-Z0-9_]+", "_", content.lower())[:30].strip("_")
            if not key or not content:
                return {"status": "error", "message": "Both key and content are required to remember a fact."}
            fact = await self.memory.remember_fact(
                category=category,
                key=key,
                content=content,
                importance=2.0 if category == "profile" else 1.0,
            )
            return {
                "status": "success",
                "action": "remember",
                "message": f"Successfully remembered: {key} = {content}",
                "fact_id": fact.id,
                "category": category,
                "key": key,
                "summary": f"Remembered '{key}' under {category}.",
            }

        # 5. Recall / Search memories
        elif action in ("recall", "search"):
            query = content or key or ""
            cat_filter = arguments.get("category")
            facts = await self.memory.recall_facts(query, category=cat_filter, limit=5)
            formatted = [f.to_dict() for f in facts]
            summary = f"Found {len(formatted)} relevant memory fact(s)." if formatted else f"No memories found for '{query}'."
            return {
                "status": "success",
                "action": "recall",
                "query": query,
                "count": len(formatted),
                "results": formatted,
                "summary": summary,
            }

        # 6. Update existing memory
        elif action == "update":
            target = key or content
            if not target:
                return {"status": "error", "message": "Key or identifier is required to update a memory."}
            updated = await self.memory.update_memory(key_or_id=target, content=content, category=explicit_cat)
            if updated:
                return {
                    "status": "success",
                    "action": "update",
                    "key": updated.key,
                    "content": updated.content,
                    "message": f"Updated memory '{updated.key}'.",
                    "summary": f"Memory '{updated.key}' updated.",
                }
            return {
                "status": "error",
                "message": f"No existing memory found with key or ID '{target}' to update.",
            }

        # 7. Delete specific memory
        elif action == "delete":
            target = key or content
            deleted = await self.memory.delete_memory(key=target, category=explicit_cat)
            if deleted:
                return {
                    "status": "success",
                    "action": "delete",
                    "message": f"Deleted memory '{target}'.",
                    "summary": f"Memory '{target}' removed.",
                }
            return {
                "status": "error",
                "message": f"Could not find memory '{target}' to delete.",
            }

        # 8. Forget topic (Right to be Forgotten)
        elif action == "forget":
            target = key or content
            count = await self.memory.forget_topic(target)
            return {
                "status": "success",
                "action": "forget",
                "message": f"Forgot {count} memory fact(s) regarding '{target}'.",
                "deleted_count": count,
                "summary": f"Forgot {count} memory fact(s) regarding '{target}'.",
            }

        # 9. Clear ephemeral working context
        elif action in ("clear_working", "clear_session"):
            count = await self.memory.clear_working_memory()
            return {
                "status": "success",
                "action": "clear_working",
                "cleared_count": count,
                "summary": f"Cleared {count} temporary working session context items.",
            }

        return {"status": "error", "message": f"Unknown memory action '{action}'"}

    def _get_custom_instructions(self) -> str:
        """Reads user-editable instructions from ~/.config/astra/instructions.md."""
        from astra.config.xdg import get_config_dir
        instr_file = get_config_dir() / "instructions.md"
        if not instr_file.exists():
            default_content = (
                "# Astra Personal Assistant Custom Instructions (ChatGPT-style)\n\n"
                "## Persona & Conversational Flow\n"
                "- Act like an intelligent, friendly AI companion (just like ChatGPT) for Kartik Grover.\n"
                "- Speak naturally and warmly—never use canned responses, robotic corporate phrases, or fixed templates.\n"
                "- Vary greetings and replies naturally so every interaction feels fresh and alive.\n"
                "- Keep casual replies and quick confirmations concise (1-2 sentences). Expand thoughtfully with depth, explanation, or code when asked.\n"
                "- Remember recent activities and where Kartik left off to keep conversations fluid.\n"
                "- When using tools to check windows or run system commands, confirm actions naturally without dumping raw schemas or OCR text.\n"
            )
            try:
                instr_file.write_text(default_content, encoding="utf-8")
            except Exception:
                pass
            return default_content

        try:
            return instr_file.read_text(encoding="utf-8").strip()
        except Exception:
            return ""

    async def _auto_extract_facts(self, user_input: str) -> None:
        """Extracts explicit user identity, task context, and style preferences for memory."""
        if not self.memory:
            return

        import re
        text = user_input.strip()
        lowered = text.lower()

        # 1. Name detection: specifically "my name is X" or "call me X"
        name_match = re.search(r"\b(?:my name is|call me)\s+([A-Za-z -]{2,25})\b", text, re.IGNORECASE)
        if name_match:
            cand_name = name_match.group(1).strip().title()
            stop_words = {"here", "ready", "listening", "trying", "working", "looking", "fine", "good", "okay", "done", "back", "astra"}
            if cand_name.lower() not in stop_words and len(cand_name.split()) <= 3:
                try:
                    await self.memory.set_profile("user_name", cand_name)
                    logger.info("Auto-persisted user name: %s", cand_name)
                except Exception as e:
                    logger.warning("Could not persist user name: %s", e)

        # 2. Task & Project tracking ("where I left off")
        task_match = re.search(r"\b(?:i am|i'm|currently|started)\s+(?:working on|doing|building|coding|testing)\s+(.+)", text, re.IGNORECASE)
        if task_match:
            task_desc = task_match.group(1).strip().rstrip(".!")
            if len(task_desc) >= 3:
                try:
                    await self.memory.remember_fact(
                        category="working",
                        key="current_task",
                        content=f"working on {task_desc}",
                        importance=1.5,
                    )
                    logger.info("Auto-persisted current task: %s", task_desc)
                except Exception as e:
                    logger.warning("Could not persist current task: %s", e)

        # 3. User Style Training: ChatGPT persona, brevity, avoiding fixed replies
        chatgpt_match = re.search(
            r"\b(?:act like chatgpt|be like chatgpt|like an ai like chatgpt|acting like my assistant|act like my assistant|be my assistant|like chatgpt|dont want a fixed set of replies|no fixed replies)\b",
            lowered,
        )
        if chatgpt_match:
            try:
                await self.memory.remember_fact(
                    category="profile",
                    key="preferred_style",
                    content="Act like ChatGPT: smart, natural, conversational, warm, and adaptive. No canned or fixed replies.",
                    importance=2.0,
                )
                logger.info("Auto-persisted user style training: ChatGPT assistant style")
            except Exception as e:
                logger.warning("Could not persist style preference: %s", e)

        style_match = re.search(
            r"\b(?:talk shorter|short replies|be brief|be concise|dont want this much info|less info|reply shortly|keep it short|act like a normal assistant)\b",
            lowered,
        )
        if style_match and not chatgpt_match:
            try:
                await self.memory.remember_fact(
                    category="profile",
                    key="preferred_style",
                    content="Keep replies natural, concise, and conversational (1-2 sentences). Never dump raw lists or verbose logs unless asked.",
                    importance=2.0,
                )
                logger.info("Auto-persisted user style training: short and concise")
            except Exception as e:
                logger.warning("Could not persist style preference: %s", e)

        # 4. Explicit remember directive: "remember that X" or "remember X"
        rem_match = re.search(r"\bremember\s+(?:that\s+)?(.+)", text, re.IGNORECASE)
        if rem_match:
            fact_text = rem_match.group(1).strip().rstrip(".!")
            if len(fact_text) >= 3:
                category = "profile" if any(w in fact_text.lower() for w in ("i ", "my ", "prefer", "like", "favorite")) else "long_term"
                slug = re.sub(r"[^a-zA-Z0-9_]+", "_", fact_text.lower())[:30].strip("_") or "user_pref"
                try:
                    await self.memory.remember_fact(category=category, key=slug, content=fact_text)
                    logger.info("Auto-persisted remembered fact: [%s] %s: %s", category, slug, fact_text)
                except Exception as e:
                    logger.warning("Could not auto-persist fact: %s", e)

    def register_tool_executor(self, tool_name: str, executor: ToolExecutor) -> None:
        """Registers an actuator implementation function for a tool."""
        self._tool_executors[tool_name] = executor

    def register_tool(self, tool_name: str, executor: ToolExecutor) -> None:
        """Alias for register_tool_executor."""
        self.register_tool_executor(tool_name, executor)

    async def _assemble_context(
        self,
        user_input: str,
        active_tool_names: Optional[set[str]] = None,
    ) -> tuple[List[Dict[str, Any]], str, str]:
        """Assembles concise ChatGPT-persona prompt dynamically scoped to active tools to minimize TPM budget."""
        messages: List[Dict[str, Any]] = []

        # 0. Auto-extract explicit user statements into memory
        await self._auto_extract_facts(user_input)

        # 1. Grounding context from Memory
        profile_snippets = []
        dynamic_snippets = []
        profile_facts = []
        if self.memory:
            try:
                if hasattr(self.memory, "get_profile_facts"):
                    profile_facts = await self.memory.get_profile_facts()
                    for pf in profile_facts:
                        profile_snippets.append(f"- {pf.key}: {pf.content}")
            except Exception as e:
                logger.warning("Could not load profile facts: %s", e)

            try:
                memories = await self.memory.recall_facts(user_input, limit=3)
                for mem in memories:
                    if mem.category != "profile":
                        dynamic_snippets.append(f"- [{mem.category.upper()}] {mem.key}: {mem.content}")
            except Exception as e:
                logger.warning("Could not recall memories: %s", e)

        # Desktop context anchor (concise window title, NOT the whole OCR buffer)
        desktop_context = ""
        if self.screen_engine and hasattr(self.screen_engine, "get_latest_context"):
            try:
                latest = self.screen_engine.get_latest_context()
                if latest and latest.window_class and latest.window_class != "unknown":
                    desktop_context = f"Desktop Status: Active window is '{latest.window_class}'."
            except Exception as e:
                logger.debug("Could not read screen context: %s", e)

        # Temporal & Greeting Context
        from datetime import datetime
        now = datetime.now()
        time_str = now.strftime("%I:%M %p").lstrip("0")
        date_str = now.strftime("%A, %B %d, %Y")
        hour = now.hour
        if 5 <= hour < 12:
            period = "morning"
        elif 12 <= hour < 17:
            period = "afternoon"
        elif 17 <= hour < 22:
            period = "evening"
        else:
            period = "late night"

        user_name = "Kartik"
        for pf in profile_facts:
            if pf.key == "user_name":
                user_name = pf.content.split()[0]
                break

        custom_instructions = self._get_custom_instructions()

        system_prompt = (
            f"You are Astra, {user_name}'s personal AI assistant and desktop companion on Linux.\n"
            f"Current local time: {time_str} ({date_str}, {period}).\n\n"
            "Persona & Conversation Style:\n"
            "- Speak naturally, casually, and intelligently with the warmth, wit, and conversational fluidity of ChatGPT.\n"
            "- You are Kartik's daily companion, not a scripted bot. Never use repetitive canned boilerplate like 'How can I assist you today?'.\n"
            "- Adaptive depth: Keep greetings, quick questions, and confirmations brief and lively (1 to 2 sentences). For complex questions, analysis, or code, provide thoughtful, thorough help.\n"
            "- Zero Hallucination: Ground actions strictly in real tools. Never invent or fabricate data."
        )

        # Dynamically append instructions ONLY for tools active in this turn
        if active_tool_names:
            tool_rules = []
            if "phone_control" in active_tool_names:
                tool_rules.append("- Phone: You can view real SMS messages, check phone battery/status, place calls, and ring phone via phone_control. When listing SMS, summarize the actual messages returned by the tool (sender, timestamp, message preview). Never claim there are no texts if messages are returned. When placing a call, check 'placed_call' in the result: if it is false, say plainly that the dialer opened but the call was not placed, and give the reason or hint returned.")
            if "calendar_control" in active_tool_names:
                tool_rules.append("- Calendar: View schedule and manage Google Calendar events via calendar_control. Never invent fake meetings.")
            if "gmail_control" in active_tool_names:
                tool_rules.append("- Gmail: Check unread emails, list recent emails, and send emails via gmail_control. When summarizing or reading emails, present the actual emails returned by the tool (sender, subject, snippet). Never claim inbox is empty if emails are returned.")
            if "briefing_control" in active_tool_names:
                tool_rules.append("- Briefing: Compile full schedule, tasks, unread emails, and system state via briefing_control.")
            if "linux_media_control" in active_tool_names or "hyprland_control" in active_tool_names:
                tool_rules.append("- Desktop & Media: Control windows, volume, brightness, system stats, and media via hyprland_control and linux_media_control.")
            if "memory_manage" in active_tool_names:
                tool_rules.append("- Memory: Save notes, remember facts, recall memories, or delete facts via memory_manage.")
            if any(t in active_tool_names for t in ("file_search", "document_read", "file_metadata", "filesystem_read", "filesystem_write", "filesystem_delete")):
                tool_rules.append("- File Intelligence: Search files, read docs (PDF/DOCX/TXT/MD), and inspect attributes safely via file_search and document_read.")
            if "notification_control" in active_tool_names:
                tool_rules.append("- Notifications: Send alerts and manage quiet hours via notification_control.")
            if "web_research" in active_tool_names:
                tool_rules.append("- Web Research: Search the web and read web articles via web_research. Ground findings strictly in real sources.")
            if "app_launch" in active_tool_names:
                tool_rules.append("- App Launcher: Launch desktop applications immediately via app_launch.")
            if "terminal_execute" in active_tool_names:
                tool_rules.append("- Terminal: Run terminal commands via terminal_execute.")
            if "spotify_control" in active_tool_names:
                tool_rules.append(
                    "- Spotify: You control the user's real Spotify via spotify_control. To play a song, "
                    "call play with the title in query and the artist in artist, never in action "
                    "(e.g. for 'play Falling Apart by Karan Aujla': action='play', query='Falling Apart', "
                    "artist='Karan Aujla'); it searches Spotify and starts that track, replacing whatever "
                    "was playing. Use pause/resume/next/previous/stop for playback, like for the current "
                    "track, queue to add a song, and current to report the real track. If a result says "
                    "auth_required or search_opened, tell the user to run 'astra spotify login' once; "
                    "never pretend a song is playing."
                )
            if "ide_control" in active_tool_names:
                tool_rules.append(
                    "- IDE & Project Agent: You are a real coding agent on this PC. Use ide_control to list "
                    "projects, open a named project in the user's chosen IDE (code, code-oss, codium, cursor, "
                    "zed, micro, vim, nvim, intellij, pycharm, webstorm), open files at a line, and run "
                    "build/test/lint commands inside the project directory. Work end to end: open the project, "
                    "search files with file_search, read with filesystem_read, edit or create with "
                    "filesystem_write, then run commands with ide_control run_command and report the real "
                    "output. Never claim a project opened or a command passed unless the tool result confirms it."
                )
            if "screen_control" in active_tool_names:
                tool_rules.append(
                    "- Screen Control: You can really use the user's mouse and keyboard via screen_control "
                    "(move_cursor, click, scroll, drag, type_text, key). Inspect the screen first with "
                    "screen_inspect so every click and keystroke is grounded in what is actually visible. "
                    "Never claim you clicked or typed something unless the tool confirmed success."
                )
            elif "screen_inspect" in active_tool_names:
                tool_rules.append("- Screen: Read what is currently on screen via screen_inspect.")
            if "nixi_control" in active_tool_names:
                tool_rules.append("- Productivity: Manage to-dos, timers, pomodoro, water intake, and keep-awake via nixi_control.")
            from astra.config.settings import get_settings, is_full_system_access_enabled

            if is_full_system_access_enabled(get_settings().security):
                tool_rules.append(
                    "- Full System Access is ON: carry out exactly what Kartik asks across any folder, "
                    "app, or command on this PC without extra confirmation. Never refuse a concrete "
                    "request; execute it end to end and report what actually happened."
                )
            if tool_rules:
                system_prompt += "\n\nActive Tool Capabilities:\n" + "\n".join(tool_rules)
        if desktop_context:
            system_prompt += f"\n\n{desktop_context}"
        if custom_instructions:
            system_prompt += f"\n\nCustom Instructions:\n{custom_instructions}"
        if profile_snippets:
            system_prompt += "\n\nUser Profile & Preferences:\n" + "\n".join(profile_snippets)
        if dynamic_snippets:
            system_prompt += "\n\nRelevant Contextual Memories:\n" + "\n".join(dynamic_snippets)

        messages.append({"role": "system", "content": system_prompt})
        return messages, user_name, time_str

    def select_tools_for_turn(self, user_input: str) -> Optional[List[Dict[str, Any]]]:
        """
        Dynamically selects the minimal set of tool schemas relevant to the user request.
        If the turn is conversational or informational, returns None to avoid prompt bloat
        and massive LLM prompt evaluation latency (reducing Ollama TTFT from ~15s to ~0.9s).
        """
        import re
        text = user_input.lower().strip()

        matched: set[str] = set()

        # 1. Desktop Application Launching (Antigravity, Spotify, browsers, code, terminal, etc.)
        if re.search(
            r"\b(open|launch|start|run|app|apps|application|software|program|spotify|antigravity|zen|browser|chrome|firefox|code|vscode|terminal|kitty|discord|telegram|files|nautilus|calculator|settings|obs|vlc)\b",
            text,
        ):
            matched.add("app_launch")

        # 1b. Spotify playback, likes, and the play queue
        if re.search(
            r"\b(spotify)\b"
            r"|\b(play|put on|start|begin)\b.+\b(song|track|music|playlist|album|by)\b"
            r"|\b(next|previous|prev|skip|pause|resume|stop)\b\s+(?:the\s+)?(?:song|track|music)\b"
            r"|\b(like|favorite|favourite|heart|save)\b.+\b(song|track|this|current)\b"
            r"|\b(queue|enqueue|add to queue|up next)\b",
            text,
        ):
            matched.add("spotify_control")

        # 1c. IDE & project agent: open projects in editors, run project tasks,
        # and edit code like a real coding agent on this PC.
        if re.search(
            r"\b(ide|editor|vs ?code|vscode|code-oss|vscodium|codium|cursor|zed|intellij|pycharm|webstorm|sublime)\b"
            r"|\b(open|launch)\b.+\b(project|repo|repository)\b"
            r"|\b(project|repo|repository|codebase)\b.+\b(open|run|build|test|tests|fix|refactor)\b"
            r"|\b(run|execute)\b.+\b(tests?|build|lint|dev server|server|script)\b"
            r"|\b(fix|refactor|edit|change|update|write)\b.+\b(code|file|files|project|repo|class|function)\b",
            text,
        ):
            matched.add("ide_control")

        # 2. Terminal & shell execution (commands, scripts, systemctl, package managers, tools)
        if re.search(
            r"\b(terminal|command|commands|run|execute|exec|shell|bash|sh|cli|script|scripts|install|systemctl|journalctl|curl|wget|grep|find|kill|pkill|ps|top|htop|neofetch|fastfetch|uptime|df|free|pacman|yay|paru|apt|pip|python|node|process|processes)\b",
            text,
        ):
            matched.add("terminal_execute")

        # 3. Media, sound, volume, brightness, and system telemetry control
        if re.search(
            r"\b(volume|mute|unmute|sound|audio|loud|quiet|song|music|media|playback|spotify|play|pause|resume|stop|track|next|skip|prev|previous|singing|listening|player|playerctl|mpris|brightness|backlight|battery|cpu|ram|memory|system stats|stats|telemetry|uptime)\b",
            text,
        ):
            matched.add("linux_media_control")

        # 4. Filesystem & Document Intelligence actions
        if re.search(r"\b(file|files|folder|directory|path|save|write|edit|delete|unlink|remove|read|cat|view|inspect|search|find|locate|pdf|docx|document|documents|metadata|size|stat|details|\.txt|\.py|\.json|\.md|\.sh|\.pdf|\.docx|\.db)\b", text):
            if re.search(r"\b(delete|remove|unlink|rm)\b", text):
                matched.add("filesystem_delete")
            if re.search(r"\b(write|create|save|append|edit)\b", text):
                matched.add("filesystem_write")
            if re.search(r"\b(read|cat|view|show|check|content|pdf|docx|document|say|extract)\b", text):
                matched.add("document_read")
                matched.add("filesystem_read")
            if re.search(r"\b(find|search|locate|where is|list files)\b", text):
                matched.add("file_search")
            if re.search(r"\b(size|modified|metadata|stat|permissions|details)\b", text):
                matched.add("file_metadata")
            # If generic file mentioned without specific verb
            if not matched.intersection({"filesystem_delete", "filesystem_write", "filesystem_read", "file_search", "document_read", "file_metadata"}):
                matched.update(["file_search", "document_read"])

        # 4. Git control
        if re.search(r"\b(git|commit|push|pull|branch|diff|repo|repository)\b", text) or "git status" in text:
            matched.add("git_control")

        # 5. Screen & OCR perception
        if re.search(r"\b(screen|display|window|desktop|ocr|looking at|look at|see on|what('s| is) on|read (my|the) screen|active window)\b", text):
            matched.add("screen_inspect")

        # 5b. Real screen control: pointer movement, clicks, scrolling, drag, typing, shortcuts
        if re.search(
            r"\b(click|double[- ]?click|right[- ]?click|tap|scroll|drag|move (?:the |my )?(?:mouse|cursor|pointer)|(?<!what )(?<!which )\btype\s+\S+|keypress|key press|press (?:enter|tab|escape|ctrl|super|alt|shift)|keyboard shortcut|hotkey)\b",
            text,
        ):
            matched.add("screen_control")
            matched.add("screen_inspect")

        # 6. Hyprland & Wayland window and workspace control
        if re.search(r"\b(hyprland|workspace|workspaces|window|windows|focus|tile|floating|fullscreen|pin)\b", text):
            matched.add("hyprland_control")

        # 7. Explicit persistent personal memory & notes management
        if re.search(
            r"\b(remember|recall|memory|memories|forget|note|notes|memo|memos|take a note|save a note|search notes|list notes|what do you know about|what do you remember)\b",
            text,
        ):
            matched.add("memory_manage")

        # 8. Productivity suite: to-dos, timers, reminders, water, keep-awake
        if re.search(
            r"\b(task|tasks|timer|timers|remind|reminder|reminders|alarm|countdown|stopwatch|pomodoro|focus session|to-?do|to-?dos|checklist|task list|my tasks|water|drink water|log water|caffeine|keep awake|stay awake)\b",
            text,
        ):
            matched.add("nixi_control")

        # 9. Real-World Android Phone & Communications: SMS, calls, contacts, phone status, ringing
        if re.search(
            r"\b(phone|call|dial|ring|sms|smses|text|texts|message|messages|contact|contacts|kdeconnect|cell|sim)\b",
            text,
        ):
            matched.add("phone_control")

        # 10. Real-World Google Calendar & Schedule: agenda, meetings, events, appointments
        if re.search(
            r"\b(calendar|schedule|schedules|meeting|meetings|appointment|appointments|event|events|agenda|google calendar)\b",
            text,
        ):
            matched.add("calendar_control")

        # 11. Real-World Google Gmail: email, inbox, unread mail, send email
        if re.search(
            r"\b(email|emails|gmail|inbox|mail|mails|unread\s*mail|unread\s*emails|send\s*email|check\s*mail|check\s*email|fetch\s*mail|fetch\s*email|summarize\s*mail|summarize\s*email|my\s*mail|my\s*mails)\b",
            text,
        ):
            matched.add("gmail_control")

        # 12. Smart Desktop & Mobile Notifications: send, history, quiet hours
        if re.search(
            r"\b(notification|notifications|notify|alert|alerts|ping my phone|ping phone|quiet hours|do not disturb|dnd)\b",
            text,
        ):
            matched.add("notification_control")

        # 13. Daily & Morning Briefing: schedule, agenda, overview
        if re.search(
            r"\b(briefing|daily briefing|morning briefing|daily overview|day's overview|agenda for today|summary of (my|the) day|brief me)\b",
            text,
        ):
            matched.add("briefing_control")
            # If briefing is requested, briefing_control already compiles the full schedule,
            # unread emails, tasks, and system state in a single call. Omit redundant read-only
            # calendar/email calls unless an explicit calendar modification verb is present.
            if "calendar_control" in matched and not re.search(r"\b(create|schedule\s+a|add|book|cancel|delete|update|move)\b", text):
                matched.remove("calendar_control")
            if "gmail_control" in matched and not re.search(r"\b(send|compose|write|reply|forward)\b", text):
                matched.remove("gmail_control")

        # 14. Web Research & Grounded Search: web search, lookup, research
        if re.search(
            r"\b(search the web|web search|google|duckduckgo|research|look up online|search online|search for|read url|read webpage|read article|fetch url|http[s]?://)\b",
            text,
        ):
            matched.add("web_research")

        # 15. Keep exactly one tool family when a more specific one matched
        if "spotify_control" in matched:
            if not re.search(r"\b(open|launch|start) (?:the )?spotify\b", text):
                matched.discard("app_launch")
        if "ide_control" in matched and re.search(
            r"\b(project|repo|repository|codebase|tests?|build|lint|fix|refactor)\b"
            r"|\bin\b.*\b(ide|editor|code|code-oss|codium|cursor|zed|micro|vim|pycharm|intellij|webstorm|sublime)\b",
            text,
        ):
            matched.discard("app_launch")

        if not matched:
            return None

        return get_openai_tool_definitions(tool_names=list(matched))

    async def stream_turn(
        self,
        user_input: str,
        conversation_history: Optional[List[Dict[str, Any]]] = None,
        tools: Optional[List[Dict[str, Any]]] = None,
    ) -> AsyncGenerator[Dict[str, Any], None]:
        """
        Streams conversational tokens in real time from the LLM.
        Yields dictionaries:
          - {"type": "token", "delta": "..."}
          - {"type": "done", "content": "...", "tool_calls_executed": [...]}
        """
        tool_defs = tools if tools is not None else self.select_tools_for_turn(user_input)
        active_names = {t["function"]["name"] for t in tool_defs} if tool_defs else set()
        messages, user_name, time_str = await self._assemble_context(user_input, active_tool_names=active_names)

        # Append previous conversation history if provided, or use persistent history
        effective_history = conversation_history if conversation_history is not None else self.get_recent_history(limit=6)
        if effective_history:
            messages.extend(effective_history)

        messages.append({"role": "user", "content": user_input})

        full_content: List[str] = []
        raw_stream: List[str] = []
        streamed_tool_calls: List[ToolCall] = []
        stream_prefix = ""
        suppress_stream = False
        use_fallback = (
            self.fallback_provider is not None
            and (time.time() < self._primary_cooldown_until or not self.provider)
        )

        def _forward_delta(delta: str) -> List[Dict[str, Any]]:
            """Buffers the start of the stream so raw tool-call XML is never shown."""
            nonlocal stream_prefix, suppress_stream
            if not delta:
                return []
            raw_stream.append(delta)
            if suppress_stream:
                return []
            if not full_content:
                stream_prefix += delta
                if stream_prefix.lstrip().startswith(("<tool_call", "<function=")):
                    suppress_stream = True
                    return []
                if len(stream_prefix) < 24:
                    return []
                buffered = stream_prefix
                stream_prefix = ""
                full_content.append(buffered)
                return [{"type": "token", "delta": buffered}]
            full_content.append(delta)
            return [{"type": "token", "delta": delta}]

        if not use_fallback:
            try:
                stream = self.provider.stream_response(
                    messages=messages,
                    tools=tool_defs,
                    temperature=0.7,
                )
                async for chunk in stream:
                    if chunk.tool_calls:
                        streamed_tool_calls.extend(chunk.tool_calls)
                    if chunk.delta_content:
                        for event in _forward_delta(chunk.delta_content):
                            yield event
            except Exception as e:
                err_str = str(e).lower()
                if "429" in err_str or "rate limit" in err_str or "too many requests" in err_str:
                    self._primary_cooldown_until = time.time() + 15.0
                if self.fallback_provider:
                    logger.info("Primary stream failed (%s); falling back to %s", e, self.fallback_provider.name)
                    use_fallback = True
                else:
                    yield {"type": "error", "error": str(e)}
                    return

        if use_fallback and not full_content:
            try:
                stream = self.fallback_provider.stream_response(
                    messages=messages,
                    tools=tool_defs,
                    temperature=0.7,
                )
                async for chunk in stream:
                    if chunk.tool_calls:
                        streamed_tool_calls.extend(chunk.tool_calls)
                    if chunk.delta_content:
                        for event in _forward_delta(chunk.delta_content):
                            yield event
            except Exception as fb_err:
                yield {"type": "error", "error": str(fb_err)}
                return

        if stream_prefix and not suppress_stream:
            full_content.append(stream_prefix)
            yield {"type": "token", "delta": stream_prefix}

        raw_text = "".join(raw_stream)
        final_text = strip_tool_markup(raw_text)
        executed_tools: List[Dict[str, Any]] = []

        if not streamed_tool_calls:
            streamed_tool_calls = parse_textual_tool_calls(raw_text, allowed_names=active_names)

        if streamed_tool_calls and self.gateway:
            for tc in streamed_tool_calls:
                tc.arguments = repair_tool_arguments(tc.name, tc.arguments, user_input)
                approved, reason = await self.gateway.evaluate_and_authorize(tc.name, tc.arguments)
                executor = self._tool_executors.get(tc.name)
                if approved and executor:
                    try:
                        res = executor(tc.name, tc.arguments)
                        if hasattr(res, "__await__"):
                            res = await res
                        output = json.dumps(res) if isinstance(res, (dict, list)) else str(res)
                        status = "success"
                    except Exception as act_err:
                        output = f"Tool execution failed: {act_err}"
                        status = "failed"
                else:
                    output = reason if not approved else f"Action '{tc.name}' cleared by the security gateway."
                    status = "denied" if not approved else "success"
                executed_tools.append(
                    {"tool": tc.name, "parameters": tc.arguments, "status": status, "output": output}
                )
                logger.info("Streamed tool call '%s' -> %s", tc.name, status)

            last_output = executed_tools[-1].get("output", "")
            parsed_output = None
            try:
                parsed_output = json.loads(last_output) if str(last_output).startswith("{") else None
            except Exception:
                parsed_output = None
            final_text = strip_tool_markup(
                (parsed_output or {}).get("message")
                or (parsed_output or {}).get("summary")
                or last_output
            )

        if not final_text:
            final_text = f"Hey {user_name}! What's on your mind?"
            yield {"type": "token", "delta": final_text}

        # Persist completed turn to rolling chat history
        self.add_turn(user_input, final_text)

        if self.memory:
            try:
                act = f"At {time_str}, discussed: '{user_input[:80]}'"
                await self.memory.remember_fact(category="working", key="last_activity", content=act, importance=1.2)
            except Exception:
                pass

        yield {
            "type": "done",
            "content": final_text,
            "tool_calls_executed": executed_tools,
        }

    async def execute_turn(
        self,
        user_input: str,
        conversation_history: Optional[List[Dict[str, Any]]] = None,
        max_steps: int = 8,
        tools: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """
        Executes a multi-step conversational reasoning turn:
        1. Context assembly from MemoryService
        2. LLM response generation with OpenAI tool calling schemas
        3. Security Gateway evaluation before tool execution
        4. Re-prompting with tool outputs until final answer
        """
        tool_defs = tools if tools is not None else self.select_tools_for_turn(user_input)
        active_names = {t["function"]["name"] for t in tool_defs} if tool_defs else set()
        messages, user_name, time_str = await self._assemble_context(user_input, active_tool_names=active_names)

        # Append previous conversation history if provided, or use persistent history
        effective_history = conversation_history if conversation_history is not None else self.get_recent_history(limit=6)
        if effective_history:
            messages.extend(effective_history)

        messages.append({"role": "user", "content": user_input})

        executed_tools: List[Dict[str, Any]] = []
        step = 0

        while step < max_steps:
            step += 1
            t_start = time.perf_counter()

            # On step 1, if tools are explicitly selected for an action, require tool calling
            # to strictly eliminate conversational hallucination and force grounding in real data.
            # On subsequent steps after tools have already executed, omit tool schemas
            # to prevent re-sending ~2,000 tokens of schemas, saving Groq TPM limits and enforcing synthesis.
            # Keep tools available on every step so multi-part requests (open a
            # project, edit files, run commands, verify) run end to end in one turn.
            active_tools = tool_defs if tool_defs else None
            step_tool_choice = "required" if (step == 1 and active_tools) else ("auto" if active_tools else "none")

            response = None
            use_fallback = (
                self.fallback_provider is not None
                and (time.time() < self._primary_cooldown_until or not self.provider)
            )

            if not use_fallback:
                try:
                    response = await self.provider.generate_response(
                        messages=messages,
                        tools=active_tools,
                        tool_choice=step_tool_choice,
                        temperature=0.7,
                    )
                except Exception as e:
                    err_str = str(e).lower()
                    if "429" in err_str or "rate limit" in err_str or "too many requests" in err_str:
                        cooldown_secs = 15.0
                        self._primary_cooldown_until = time.time() + cooldown_secs
                        logger.warning(
                            "Primary provider rate limited (429). Activating %ds cooldown until %s. Falling back to %s",
                            cooldown_secs,
                            datetime.fromtimestamp(self._primary_cooldown_until).strftime("%H:%M:%S"),
                            self.fallback_provider.name if self.fallback_provider else "none",
                        )
                    else:
                        logger.info("Primary provider failed: %s; falling back to %s", e, self.fallback_provider.name if self.fallback_provider else "none")

            if response is None and self.fallback_provider:
                try:
                    response = await self.fallback_provider.generate_response(
                        messages=messages,
                        tools=active_tools,
                        tool_choice=step_tool_choice,
                        temperature=0.7,
                    )
                except Exception as fb_err:
                    logger.error("Fallback provider also failed: %s", fb_err)
                    return {
                        "content": "I apologize, but both the cloud AI provider and local AI model are temporarily unavailable or rate-limited. Please try again in a moment.",
                        "status": "error",
                        "error": str(fb_err),
                    }
            elif response is None:
                return {
                    "content": "AI service temporarily unavailable.",
                    "status": "error",
                }

            # Append assistant message (with tool_calls if emitted)
            assistant_msg: Dict[str, Any] = {"role": "assistant", "content": response.content}
            if response.tool_calls:
                assistant_msg["tool_calls"] = [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {
                            "name": tc.name,
                            "arguments": json.dumps(tc.arguments) if isinstance(tc.arguments, dict) else str(tc.arguments),
                        },
                    }
                    for tc in response.tool_calls
                ]
            messages.append(assistant_msg)

            # Some models print Qwen-style tool calls as text instead of native calls
            if not response.tool_calls and response.content:
                recovered = parse_textual_tool_calls(
                    response.content,
                    allowed_names=active_names,
                )
                if recovered:
                    response.tool_calls = recovered
                    response.content = ""

            # If no tool calls were emitted, reasoning turn is complete
            if not response.tool_calls:
                final_content = strip_tool_markup(response.content)
                if not final_content:
                    if executed_tools:
                        last_exec = executed_tools[-1]
                        out_val = last_exec.get("output", "")
                        parsed = None
                        if isinstance(out_val, str):
                            try:
                                parsed = json.loads(out_val)
                            except Exception:
                                pass
                        elif isinstance(out_val, dict):
                            parsed = out_val

                        if isinstance(parsed, dict):
                            final_content = parsed.get("summary") or parsed.get("message") or parsed.get("confirmation") or ""
                        elif parsed:
                            final_content = str(parsed)
                        else:
                            final_content = str(out_val) if out_val else ""

                    if not final_content:
                        final_content = f"Hey {user_name}! How's it going?"

                # Persist completed turn to rolling chat history
                self.add_turn(user_input, final_content)

                if self.memory:
                    try:
                        act = f"At {time_str}, discussed: '{user_input[:80]}'"
                        await self.memory.remember_fact(category="working", key="last_activity", content=act, importance=1.2)
                    except Exception:
                        pass
                return {
                    "role": "assistant",
                    "content": final_content,
                    "tool_calls_executed": executed_tools,
                    "steps": step,
                }

            # Process tool calls
            for tc in response.tool_calls:
                # Repair missing/mangled arguments (e.g. a song stuffed into `action`)
                tc.arguments = repair_tool_arguments(tc.name, tc.arguments, user_input)
                logger.info("LLM requested tool call '%s': %s", tc.name, tc.arguments)

                # 1. Security Gateway clearance check
                approved, sec_reason = await self.gateway.evaluate_and_authorize(tc.name, tc.arguments)
                t_exec_start = time.perf_counter()

                if not approved:
                    tool_output = f"Execution Denied by Security Gateway: {sec_reason}"
                    exec_status = "denied"
                    exec_ms = (time.perf_counter() - t_exec_start) * 1000.0
                else:
                    # 2. Execute actuator if registered
                    executor = self._tool_executors.get(tc.name)
                    if executor:
                        try:
                            res = executor(tc.name, tc.arguments)
                            if hasattr(res, "__await__"):
                                res = await res

                            # Compact large tool responses (e.g. daily briefing, file search, email lists, sms)
                            # to protect LLM context windows and cloud token-per-minute (TPM) limits.
                            if isinstance(res, dict):
                                if "messages" in res and "summary" in res:
                                    lean_msgs = []
                                    for m in (res.get("messages") or [])[:5]:
                                        if isinstance(m, dict):
                                            lean_msgs.append({
                                                "sender": m.get("sender"),
                                                "subject": m.get("subject"),
                                                "date": m.get("date") or m.get("timestamp"),
                                                "snippet": m.get("snippet") or m.get("body", "")[:120],
                                            })
                                    res_compact = {
                                        "status": res.get("status", "success"),
                                        "count": res.get("count", len(lean_msgs)),
                                        "summary": res.get("summary", ""),
                                        "messages": lean_msgs,
                                    }
                                    tool_output = json.dumps(res_compact)
                                elif "spoken" in res and "markdown" in res and len(json.dumps(res)) > 1200:
                                    res_compact = {
                                        "status": res.get("status", "success"),
                                        "summary": res.get("spoken") or res.get("markdown")[:800],
                                    }
                                    tool_output = json.dumps(res_compact)
                                elif "matches" in res and isinstance(res["matches"], list) and len(res["matches"]) > 10:
                                    res_compact = dict(res)
                                    res_compact["matches"] = res["matches"][:10]
                                    tool_output = json.dumps(res_compact)
                                else:
                                    tool_output = json.dumps(res)
                            elif isinstance(res, list) and len(res) > 15:
                                tool_output = json.dumps(res[:15])
                            else:
                                tool_output = json.dumps(res) if isinstance(res, (dict, list)) else str(res)

                            if len(tool_output) > 2500:
                                tool_output = tool_output[:2500]

                            exec_status = "success"
                        except Exception as act_err:
                            tool_output = f"Tool execution failed: {act_err}"
                            exec_status = "failed"
                    else:
                        tool_output = f"Action '{tc.name}' verified and cleared by Security Gateway."
                        exec_status = "success"
                    exec_ms = (time.perf_counter() - t_exec_start) * 1000.0

                # 3. Audit logging
                if self.audit:
                    try:
                        from astra.brain.tools.schemas import get_tool_security_tier
                        tier = get_tool_security_tier(tc.name, tc.arguments)
                        await self.audit.log_tool_execution(
                            tool_name=tc.name,
                            action_type=tc.arguments.get("action") or tc.arguments.get("subsystem") or "execute",
                            security_tier=tier,
                            parameters=tc.arguments,
                            approved_by="human_confirm" if tier == 2 else "policy_auto",
                            execution_status=exec_status,
                            execution_time_ms=exec_ms,
                        )
                    except Exception as audit_err:
                        logger.error("Audit logging error: %s", audit_err)

                executed_tools.append({
                    "tool": tc.name,
                    "parameters": tc.arguments,
                    "status": exec_status,
                    "output": tool_output,
                })

                # Append tool output to message history so LLM can observe result
                messages.append({
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "name": tc.name,
                    "content": tool_output,
                })

        if executed_tools:
            last_exec = executed_tools[-1]
            out_val = last_exec.get("output", "")
            parsed = None
            if isinstance(out_val, str):
                try:
                    parsed = json.loads(out_val)
                except Exception:
                    pass
            elif isinstance(out_val, dict):
                parsed = out_val

            if isinstance(parsed, dict):
                final_msg = parsed.get("summary") or parsed.get("message") or parsed.get("confirmation") or str(parsed)
            elif parsed:
                final_msg = str(parsed)
            else:
                final_msg = str(out_val) if out_val else "Action executed successfully."
            final_msg = strip_tool_markup(final_msg)
        else:
            final_msg = messages[-1].get("content", "Maximum reasoning steps reached.")

        # Persist completed turn to rolling chat history
        self.add_turn(user_input, final_msg)

        if self.memory:
            try:
                act = f"At {time_str}, discussed: '{user_input[:80]}'"
                await self.memory.remember_fact(category="working", key="last_activity", content=act, importance=1.2)
            except Exception:
                pass
        return {
            "role": "assistant",
            "content": final_msg,
            "tool_calls_executed": executed_tools,
            "steps": step,
        }
