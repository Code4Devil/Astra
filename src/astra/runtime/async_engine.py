"""
Asynchronous Astra Engine coordinating Perception, Brain, Security, Capabilities,
Memory, and Event-driven Communication.
"""

import asyncio
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional
import uuid

from astra.brain.context import ContextEngine
from astra.brain.intent import IntentEngine
from astra.brain.llm import get_llm_client, LocalLLMClient
from astra.brain.model_router import ModelRouter
from astra.brain.planner import Planner
from astra.capabilities.base import CapabilityRegistry
from astra.capabilities.browser import BrowserCapability
from astra.capabilities.files import FilesCapability
from astra.capabilities.git import GitCapability
from astra.capabilities.ide import IDECapability
from astra.capabilities.linux import LinuxCapability
from astra.capabilities.terminal import TerminalCapability
from astra.communication.event_bus import AsyncEventBus, EventType, get_event_bus
from astra.memory.memory_manager import MemoryManager
from astra.models.schemas import ExecutionPlan, Intent, SecurityLevel, Task, TaskStatus, UserConfirmationRequest
from astra.perception.text import TextPerception
from astra.runtime.lifecycle import LifecycleManager
from astra.runtime.service_registry import ServiceRegistry
from astra.security.gate import SecurityGate
from astra.utils.logging import setup_logger

logger = setup_logger("astra.runtime.async_engine")


class AsyncAstraEngine:
    """
    Asynchronous coordination engine for the Astra Personal AI Operating Runtime.
    Provides non-blocking event-driven execution, real-time token streaming,
    and interactive security verification over the AsyncEventBus.
    """

    def __init__(
        self,
        event_bus: Optional[AsyncEventBus] = None,
        confirmation_callback: Optional[Callable[[UserConfirmationRequest], bool]] = None
    ) -> None:
        self.registry = ServiceRegistry()
        self.lifecycle = LifecycleManager(self.registry)
        self.event_bus = event_bus or get_event_bus()

        # 1. Memory Subsystem
        self.memory_manager = MemoryManager()
        self.registry.register(MemoryManager, self.memory_manager)

        # 2. Perception & Security
        self.text_perception = TextPerception()
        self.security_gate = SecurityGate(confirmation_callback=confirmation_callback)

        # Pending security challenge futures: request_id -> asyncio.Future
        self._pending_challenges: Dict[str, asyncio.Future[bool]] = {}

        # 3. Brain Subsystem
        self.intent_engine = IntentEngine()
        self.context_engine = ContextEngine(self.memory_manager)
        self.planner = Planner()
        self.model_router = ModelRouter()
        self.llm_client: LocalLLMClient = get_llm_client()

        # 4. Capabilities Subsystem
        self.capability_registry = CapabilityRegistry()
        self._register_default_capabilities()

        logger.info("Async Astra Engine initialized.")

    def _register_default_capabilities(self) -> None:
        self.capability_registry.register(BrowserCapability())
        self.capability_registry.register(GitCapability())
        self.capability_registry.register(LinuxCapability())
        self.capability_registry.register(FilesCapability())
        self.capability_registry.register(TerminalCapability())
        self.capability_registry.register(IDECapability())

    def _check_immediate_conversational_response(self, perceived_text: str, context: Optional[Dict[str, Any]] = None) -> Optional[str]:
        """Provides instant articulate persona responses without LLM latency."""
        low = perceived_text.lower().strip()
        cleaned_low = low.strip(".!?,")

        # 1. Creator query - strictly acknowledge Kartik Grover
        if any(w in low for w in ["who made you", "who created you", "who built you", "who programmed you", "who is your creator"]):
            creator = self.memory_manager.get_profile("creator") or self.memory_manager.get_profile("user_name") or "Kartik Grover"
            return f"◈ System Origin: I was created and developed by {creator} as a personal AI operating runtime for Linux."

        # 2. Greetings & pleasantries
        greetings = ["hello", "hi", "hey", "good morning", "good afternoon", "good evening", "greetings"]
        if any(cleaned_low == g or cleaned_low.startswith(g + " ") or cleaned_low.startswith(g + ",") for g in greetings):
            user_name = (context.get("user") if context else None) or self.memory_manager.get_profile("user_name") or "Kartik"
            return f"Hello {user_name}! I am online, listening, and ready to assist you."

        if any(w in low for w in ["how are you", "how's it going", "how are you doing"]):
            return "I am operating at peak efficiency, ready to assist you with tasks, search the web, or control your system."

        # 3. User Identity & memory recall
        if any(w in low for w in ["what is my name", "who am i"]):
            user_name = (context.get("user") if context else None) or self.memory_manager.get_profile("user_name")
            if user_name and user_name != "User":
                return f"◈ Memory Recall: Your name is {user_name}."
            return "◈ Memory: I don't have your name stored yet. Say 'my name is <name>' to store it in your profile!"

        # 4. Astra Identity
        if any(w in low for w in ["who are you", "what is astra", "what are you"]):
            return (
                "◈ ASTRA PERSONAL AI RUNTIME ◈\n\n"
                "I am Astra, your Personal AI Operating Layer and Runtime for Linux.\n"
                "I coordinate Perception, Reasoning (Brain), 5-tier Memory, and Capabilities to automate desktop actions, "
                "search the web, manage git repositories, inspect files, and execute system commands."
            )

        return None

    def _generate_deterministic_response(self, intent: Intent, perceived_text: str, context: Optional[Dict[str, Any]] = None) -> str:
        """Generates rich, articulate answers when local LLM is offline or for direct memory lookups."""
        immediate = self._check_immediate_conversational_response(perceived_text, context)
        if immediate:
            return immediate

        low = perceived_text.lower()

        if any(w in low for w in ["who made you", "who created you", "who built you"]):
            creator = self.memory_manager.get_profile("creator") or self.memory_manager.get_profile("user_name") or "Kartik Grover"
            return f"◈ System Origin: I was created and developed by {creator} as a personal AI operating runtime for Linux."

        # Greetings & conversational pleasantries
        greetings = ["hello", "hi", "hey", "good morning", "good afternoon", "good evening", "greetings"]
        cleaned_low = low.strip(".!?,")
        if any(cleaned_low == g or cleaned_low.startswith(g + " ") or cleaned_low.startswith(g + ",") for g in greetings):
            user_name = (context.get("user") if context else None) or self.memory_manager.get_profile("user_name") or "Kartik"
            return f"Hello {user_name}! I am online, listening, and ready to assist you."

        if any(w in low for w in ["how are you", "how's it going", "how are you doing"]):
            return "I am operating at peak efficiency, ready to assist you with tasks, search the web, or control your system."

        if any(w in low for w in ["what is my name", "who am i"]):
            user_name = (context.get("user") if context else None) or self.memory_manager.get_profile("user_name")
            if user_name and user_name != "User":
                return f"◈ Memory Recall: Your name is {user_name}."
            return "◈ Memory: I don't have your name stored yet. Say 'my name is <name>' to store it in your profile!"

        if any(w in low for w in ["what do you remember", "show memories", "list memories", "show memory"]):
            facts = self.memory_manager.list_memories(category="long_term", limit=10)
            if facts:
                items = "\n".join(f"• {f.content}" for f in facts)
                return f"◈ Stored Long-Term Memories:\n{items}"
            return "◈ Memory: No long-term facts stored yet. Say 'remember that <fact>' to record one."

        if "philosophy" in low:
            return (
                "◈ ASTRA CORE PHILOSOPHY & PRODUCT VALUES ◈\n\n"
                "1. Reliability over cleverness: Deterministic planning ensures predictable system control.\n"
                "2. Deterministic planning when possible: Actions are mapped to DAG tasks before execution.\n"
                "3. Memory before personality: Multi-tier SQLite memory preserves context across sessions.\n"
                "4. User control over automation: Dangerous operations (Level 2) strictly require user consent.\n\n"
                "Rule: Perception never calls capabilities directly. Everything routes through the Brain Planner."
            )

        if any(w in low for w in ["who are you", "what is astra", "what are you"]):
            return (
                "◈ ASTRA PERSONAL AI RUNTIME ◈\n\n"
                "I am Astra, your Personal AI Operating Layer and Runtime for Linux.\n"
                "I coordinate Perception, Reasoning (Brain), 5-tier Memory, and Capabilities to automate desktop actions, "
                "search the web, manage git repositories, inspect files, and execute system commands."
            )

        if any(w in low for w in ["help", "what can you do", "commands", "capabilities"]):
            return (
                "◈ ASTRA CAPABILITIES & COMMANDS ◈\n\n"
                "You can direct me to execute actions or reason about tasks:\n"
                "• Browser: 'open browser and search for <topic>'\n"
                "• Git: 'git status', 'git commit <message>', 'git push'\n"
                "• Linux: 'set volume <0-100>', 'open app <name>', 'notify <msg>'\n"
                "• Files: 'create file <path> with content <text>', 'delete file <path>'\n"
                "• Terminal: 'run command <cmd>'\n"
                "• Reasoning: Ask any question (start Ollama with `ollama serve` for full generative LLM chat)."
            )

        return f"I heard you say: '{perceived_text}'. I am ready for your questions, web searches, Spotify commands, or desktop actions."

    def resolve_confirmation(self, request_id: str, approved: bool) -> bool:
        """
        Resolves an awaiting Level 2 security challenge (e.g. from the UI or CLI).
        """
        future = self._pending_challenges.get(request_id)
        if future and not future.done():
            future.set_result(approved)
            logger.info(f"Resolved pending security challenge {request_id}: approved={approved}")
            return True
        logger.warning(f"No active challenge found for ID: {request_id}")
        return False

    async def execute_request_async(
        self,
        raw_user_input: str,
        timeout_seconds: float = 120.0
    ) -> Dict[str, Any]:
        """
        Executes a user request asynchronously, broadcasting pipeline events:
        Perception -> Brain -> Security -> Capability DAG -> Memory.
        """
        logger.info(f"Async processing user input: '{raw_user_input}'")

        # Broadcast input received
        await self.event_bus.publish(
            EventType.INPUT_RECEIVED,
            {"raw_input": raw_user_input}
        )

        # 1. Perception
        perceived_text = self.text_perception.process_text(raw_user_input)

        # 2. Brain Subsystem
        # Fast, robust deterministic pattern matching first to avoid slow 10-second JSON LLM overhead
        intent = self.intent_engine.parse(perceived_text)

        await self.event_bus.publish(
            EventType.INTENT_PARSED,
            {
                "intent_id": intent.intent_id,
                "domain": intent.domain,
                "action": intent.action,
                "parameters": intent.parameters,
            }
        )

        context: Dict[str, Any] = self.context_engine.assemble_context(perceived_text)
        model_name: str = f"{self.llm_client.provider}:{self.llm_client.default_model}"
        plan: ExecutionPlan = self.planner.create_plan(intent=intent, context=context)

        await self.event_bus.publish(
            EventType.PLAN_CREATED,
            {
                "plan_id": plan.plan_id,
                "task_count": len(plan.tasks),
                "tasks": [
                    {
                        "task_id": t.task_id,
                        "capability": t.capability_name,
                        "action": t.action_name,
                        "level": t.security_level.name
                    }
                    for t in plan.tasks
                ]
            }
        )

        task_results: List[Dict[str, Any]] = []
        ai_narrative: str = ""

        # 3 & 4. Security & Capabilities Execution
        for task in plan.tasks:
            await self.event_bus.publish(
                EventType.TASK_STARTED,
                {
                    "task_id": task.task_id,
                    "capability": task.capability_name,
                    "action": task.action_name,
                    "parameters": task.parameters
                }
            )

            # Security clearance
            clearance_granted = False
            if task.security_level in (SecurityLevel.LEVEL_0, SecurityLevel.LEVEL_1):
                clearance_granted = True
            elif task.security_level == SecurityLevel.LEVEL_2:
                # Check if gate has an immediate sync callback
                if self.security_gate.confirmation_callback:
                    req = UserConfirmationRequest(
                        task_id=task.task_id,
                        capability_name=task.capability_name,
                        action_name=task.action_name,
                        description=f"Level 2 clearance needed for {task.capability_name}.{task.action_name}"
                    )
                    clearance_granted = self.security_gate.confirmation_callback(req)
                else:
                    # Async challenge via event bus
                    req_id = str(uuid.uuid4())
                    loop = asyncio.get_running_loop()
                    future: asyncio.Future[bool] = loop.create_future()
                    self._pending_challenges[req_id] = future

                    await self.event_bus.publish(
                        EventType.SECURITY_CHALLENGE,
                        {
                            "request_id": req_id,
                            "task_id": task.task_id,
                            "capability": task.capability_name,
                            "action": task.action_name,
                            "description": f"Level 2 clearance required for {task.capability_name}.{task.action_name}"
                        }
                    )

                    try:
                        clearance_granted = await asyncio.wait_for(future, timeout=30.0)
                    except asyncio.TimeoutError:
                        clearance_granted = False
                    finally:
                        self._pending_challenges.pop(req_id, None)

            if not clearance_granted:
                task.status = TaskStatus.FAILED
                task.error = f"Security clearance denied for {task.security_level.name}"
                task_results.append({"task_id": task.task_id, "status": "DENIED", "error": task.error})
                await self.event_bus.publish(
                    EventType.TASK_FAILED,
                    {"task_id": task.task_id, "error": task.error}
                )
                continue

            # Execute capability
            cap = self.capability_registry.get(task.capability_name)
            if cap:
                task.status = TaskStatus.RUNNING
                # Run execution in executor so long synchronous operations do not block the event loop
                loop = asyncio.get_running_loop()
                res = await loop.run_in_executor(None, cap.execute, task.action_name, task.parameters)
                if res.success:
                    task.status = TaskStatus.COMPLETED
                    task.result = res.data
                    task_results.append({"task_id": task.task_id, "status": "SUCCESS", "data": res.data})
                    await self.event_bus.publish(
                        EventType.TASK_COMPLETED,
                        {"task_id": task.task_id, "data": res.data}
                    )
                else:
                    task.status = TaskStatus.FAILED
                    task.error = res.error
                    task_results.append({"task_id": task.task_id, "status": "FAILED", "error": res.error})
                    await self.event_bus.publish(
                        EventType.TASK_FAILED,
                        {"task_id": task.task_id, "error": res.error}
                    )
            elif task.capability_name == "memory":
                # Handle explicit memory commands
                task.status = TaskStatus.RUNNING
                if task.action_name == "remember":
                    fact = task.parameters.get("fact", "")
                    key = f"fact_{int(datetime.now(timezone.utc).timestamp())}"
                    self.memory_manager.remember(key, fact)
                    ai_narrative = f"◈ Memory committed: I will remember that '{fact}'."
                elif task.action_name == "set_name":
                    name = task.parameters.get("name", "")
                    self.memory_manager.set_profile("user_name", name)
                    self.memory_manager.set_profile("creator", name)
                    ai_narrative = f"◈ Profile updated: Nice to meet you, {name}. I have stored you as my creator and primary user in profile memory."
                elif task.action_name == "set_preference":
                    pref = task.parameters.get("preference", "")
                    self.memory_manager.set_profile(f"like_{int(datetime.now(timezone.utc).timestamp())}", pref)
                    ai_narrative = f"◈ Preference recorded: I noted that you like '{pref}'."
                elif task.action_name == "set_project":
                    proj = task.parameters.get("project", "")
                    self.memory_manager.update_project_progress("active_project", {"name": proj, "status": "active"})
                    self.memory_manager.set_profile("current_project", proj)
                    ai_narrative = f"◈ Project context updated: Active project set to '{proj}'."
                elif task.action_name == "set_role":
                    role = task.parameters.get("role", "")
                    self.memory_manager.set_profile("role", role)
                    ai_narrative = f"◈ Profile updated: Role recorded as '{role}'."
                elif task.action_name == "clear":
                    self.memory_manager.clear_all_memories()
                    ai_narrative = "◈ Memory cleared: All profile context and remembered facts have been wiped."
                else:
                    ai_narrative = f"◈ Memory action '{task.action_name}' completed."

                task.status = TaskStatus.COMPLETED
                task.result = {"response": ai_narrative}
                task_results.append({"task_id": task.task_id, "status": "SUCCESS", "data": task.result})
                await self.event_bus.publish(
                    EventType.TASK_COMPLETED,
                    {"task_id": task.task_id, "data": task.result}
                )
                await self.event_bus.publish(
                    EventType.LLM_RESPONSE,
                    {"response": ai_narrative, "intent_id": intent.intent_id}
                )

            else:
                # General query reasoning / conversational response
                task.status = TaskStatus.RUNNING

                # Check immediate deterministic persona responses first
                ai_narrative = self._check_immediate_conversational_response(perceived_text, context) or ""

                if not ai_narrative and await self.llm_client.is_model_ready_async():
                    creator = self.memory_manager.get_profile("creator") or "Kartik Grover"
                    sys_content = (
                        f"You are Astra, a personal AI operating runtime for Linux, created and developed by {creator}.\n"
                        f"{creator} is your creator and primary developer.\n"
                        "Be concise, helpful, and technically precise.\n"
                    )
                    user_name = context.get("user")
                    if user_name and user_name != "User" and user_name != creator:
                        sys_content += f"The user is {user_name}.\n"
                    facts = context.get("facts", [])
                    if facts:
                        sys_content += "Relevant facts from your long-term memory:\n"
                        for f in facts[:8]:
                            sys_content += f"- {f}\n"

                    messages = [
                        {"role": "system", "content": sys_content}
                    ]

                    # Multi-turn conversation memory: include up to 4 recent turns so Astra naturally recalls context
                    recent = context.get("recent_conversation", [])
                    if isinstance(recent, list):
                        for turn in reversed(recent[:4]):
                            if isinstance(turn, dict):
                                u = turn.get("input")
                                r = turn.get("response")
                                if u and r:
                                    messages.append({"role": "user", "content": u})
                                    messages.append({"role": "assistant", "content": r})

                    messages.append({"role": "user", "content": perceived_text})
                    tokens: List[str] = []
                    try:
                        async for token in self.llm_client.stream_chat_async(messages):
                            tokens.append(token)
                            await self.event_bus.publish(
                                EventType.LLM_TOKEN,
                                {"token": token, "intent_id": intent.intent_id}
                            )
                        ai_narrative = "".join(tokens).strip()
                    except Exception as ex:
                        logger.warning(f"Streaming LLM failed: {ex}")
                        ai_narrative = ""

                # Guaranteed rich fallback if LLM is not ready or produced empty output
                if not ai_narrative:
                    ai_narrative = self._generate_deterministic_response(intent, perceived_text, context)

                task.status = TaskStatus.COMPLETED
                task.result = {"response": ai_narrative}
                task_results.append({"task_id": task.task_id, "status": "SUCCESS", "data": task.result})
                await self.event_bus.publish(
                    EventType.LLM_RESPONSE,
                    {"response": ai_narrative, "intent_id": intent.intent_id}
                )
                await self.event_bus.publish(
                    EventType.TASK_COMPLETED,
                    {"task_id": task.task_id, "data": task.result}
                )

        # Synthesize capability narrative if this was a capability plan
        if not ai_narrative and task_results:
            success_tasks = [t for t in task_results if t.get("status") == "SUCCESS"]
            denied_tasks = [t for t in task_results if t.get("status") == "DENIED"]
            failed_tasks = [t for t in task_results if t.get("status") == "FAILED"]

            lines = []
            if success_tasks:
                for st in success_tasks:
                    d = st.get("data")
                    if isinstance(d, dict) and d.get("message"):
                        lines.append(str(d["message"]))
                    elif isinstance(d, dict):
                        for k, v in d.items():
                            if v:
                                lines.append(f"{k.replace('_', ' ').capitalize()}: {v}")
                    elif d:
                        lines.append(f"{d}")
                if not lines:
                    lines.append(f"Executed action: {intent.domain}.{intent.action}")

            if denied_tasks:
                lines.append(f"Security clearance denied for {intent.domain}.{intent.action}.")

            if failed_tasks:
                for ft in failed_tasks:
                    lines.append(f"Execution error: {ft.get('error', 'Execution failed')}")

            ai_narrative = "\n".join(lines)
            await self.event_bus.publish(
                EventType.LLM_RESPONSE,
                {"response": ai_narrative, "intent_id": intent.intent_id}
            )

        # 5. Memory persistence
        self.memory_manager.add_working_context(
            key=intent.intent_id,
            value={"input": raw_user_input, "plan": plan.plan_id, "response": ai_narrative}
        )
        self.memory_manager.record_execution(
            action_name=f"{intent.domain}.{intent.action}",
            result={"results": task_results}
        )

        # 6. Automatic background conversation learning & search insight extraction
        self._extract_and_learn_conversation(raw_user_input, ai_narrative, intent, task_results)

        return {
            "intent_id": intent.intent_id,
            "domain": intent.domain,
            "action": intent.action,
            "model_used": model_name,
            "task_results": task_results,
            "ai_response": ai_narrative
        }

    def _extract_and_learn_conversation(
        self,
        user_input: str,
        ai_response: str,
        intent: Intent,
        task_results: List[Dict[str, Any]]
    ) -> None:
        """
        Automatically extracts user preferences, active projects, facts, and search topics
        during natural conversation and saves them into SQLite Long-Term and Profile memory.
        """
        low = user_input.lower().strip()
        ts = int(datetime.now(timezone.utc).timestamp())

        try:
            # 1. Automatic Search & Research History Logging
            if intent.domain == "browser" and intent.action == "search":
                query = intent.parameters.get("query", "")
                if query:
                    self.memory_manager.remember(
                        key=f"search_{ts}",
                        fact=f"User researched and searched for: '{query}'",
                        metadata={"query": query, "type": "web_search", "timestamp": ts}
                    )

            # 2. Automatic Likes & Preferences ("I like...", "I love...", "My favorite...")
            for pref_phrase in ["i like ", "i love ", "i really enjoy ", "i prefer ", "my favorite "]:
                if pref_phrase in low:
                    idx = low.find(pref_phrase) + len(pref_phrase)
                    extracted = user_input[idx:].split(".")[0].split(",")[0].strip()
                    if 2 < len(extracted) < 80:
                        self.memory_manager.remember(
                            key=f"pref_{ts}",
                            fact=f"User preference: {pref_phrase.strip()} {extracted}",
                            metadata={"category": "preference", "detail": extracted}
                        )
                        break

            # 3. Automatic Work & Project Tracking ("I'm working on...", "I am building...")
            for work_phrase in ["i'm working on ", "i am working on ", "my project is ", "i'm building ", "i am building "]:
                if work_phrase in low:
                    idx = low.find(work_phrase) + len(work_phrase)
                    extracted = user_input[idx:].split(".")[0].strip()
                    if 2 < len(extracted) < 100:
                        self.memory_manager.update_project_progress("active_project", {"project": extracted, "updated_at": ts})
                        self.memory_manager.set_profile("current_project", extracted)
                        self.memory_manager.remember(
                            key=f"proj_{ts}",
                            fact=f"User is actively working on: {extracted}",
                            metadata={"category": "project", "detail": extracted}
                        )
                        break

            # 4. Automatic Technology Stack & Tools mentioned
            tech_keywords = [
                "python", "rust", "c++", "javascript", "typescript", "go",
                "arch linux", "cachyos", "ubuntu", "hyprland", "wayland",
                "docker", "kubernetes", "ollama", "git", "neovim", "vscode"
            ]
            for tech in tech_keywords:
                if tech in low:
                    self.memory_manager.set_profile(f"tech_{tech.replace(' ', '_')}", tech)

        except Exception as e:
            logger.debug(f"Error in automatic conversation learning: {e}")
