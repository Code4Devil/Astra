"""
Context Engine for aggregating conversation context, system state, and active memory.
"""

from typing import Any, Dict
from astra.memory.memory_manager import MemoryManager
from astra.utils.logging import setup_logger

logger = setup_logger("astra.brain.context")


class ContextEngine:
    """Aggregates memory context for reasoning."""

    def __init__(self, memory_manager: MemoryManager):
        self.memory_manager = memory_manager

    def assemble_context(self, current_intent_text: str) -> Dict[str, Any]:
        """Assembles unified context dictionary from memory tiers."""
        profile_user = self.memory_manager.get_profile("user_name") or "User"
        active_project = self.memory_manager.get_working_context("active_project")
        history = self.memory_manager.list_memories(category="working", limit=5)
        long_term_facts = self.memory_manager.list_memories(category="long_term", limit=10)
        profile_items = self.memory_manager.list_memories(category="profile", limit=10)

        facts = []
        for p in profile_items:
            facts.append(f"User Profile [{p.key}]: {p.content}")
        for m in long_term_facts:
            facts.append(f"Remembered Fact [{m.key}]: {m.content}")

        # Also pull any specific memories related to the active query
        query_mems = self.memory_manager.search_memories(current_intent_text, limit=3)
        for qm in query_mems:
            q_fact = f"Relevant Memory [{qm.key}]: {qm.content}"
            if q_fact not in facts:
                facts.append(q_fact)

        logger.info(f"Assembling context for intent: '{current_intent_text}' (found {len(facts)} memory facts)")

        return {
            "user": profile_user,
            "active_project": active_project,
            "recent_conversation": [h.content for h in history],
            "facts": facts,
            "query": current_intent_text
        }
