"""
Unified Async Memory Service for Astra 2.0.

Implements the 5-tier memory model with hybrid retrieval:
Score = 0.45 * BM25 + 0.45 * VectorKNN + 0.10 * (Importance * e^(-lambda * delta_t))
Supports automated decay, consolidation, and the 'Right to be Forgotten'.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import math
from pathlib import Path
from typing import Any, Dict, List, Optional
import aiosqlite
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from astra.config.settings import get_settings
from astra.database.engine import (
    _resolve_safe_db_path,
    async_session_scope,
    create_database_engine,
    get_session_factory,
    init_database,
)
from astra.database.fts import search_memory_facts_fts
from astra.database.models import MemoryFact, Project, Task, User
from astra.database.vector import (
    delete_fact_vector,
    generate_deterministic_embedding,
    search_facts_knn,
    upsert_fact_vector,
)


@dataclass
class MemorySearchResult:
    """Represents a scored result from hybrid memory retrieval."""
    fact_id: str
    category: str
    key: str
    content: str
    context_tags: List[str]
    importance: float
    access_count: int
    last_accessed_at: datetime
    created_at: datetime
    score: float
    bm25_score: float = 0.0
    vector_score: float = 0.0
    decayed_importance: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "fact_id": self.fact_id,
            "category": self.category,
            "key": self.key,
            "content": self.content,
            "context_tags": self.context_tags,
            "importance": self.importance,
            "access_count": self.access_count,
            "last_accessed_at": self.last_accessed_at.isoformat() if self.last_accessed_at else None,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "score": round(self.score, 4),
            "bm25_score": round(self.bm25_score, 4),
            "vector_score": round(self.vector_score, 4),
            "decayed_importance": round(self.decayed_importance, 4),
        }


class MemoryService:
    """
    Central Asynchronous Memory Service managing persistence, retrieval,
    and retention across Profile, Working, Project, Long-term, and Execution tiers.
    """

    def __init__(
        self,
        engine: Optional[AsyncEngine] = None,
        db_path: Optional[Path] = None,
        decay_rate: float = 0.05,  # lambda for exponential decay per day
    ):
        settings = get_settings()
        raw_path = db_path or settings.get_db_path()
        self.db_path = _resolve_safe_db_path(raw_path)
        self.engine = engine or create_database_engine(db_path=self.db_path)
        self.session_factory: async_sessionmaker[AsyncSession] = get_session_factory(self.engine)
        self.decay_rate = decay_rate

    async def initialize(self) -> None:
        """Initializes database schema, FTS5 triggers, and vector tables."""
        await init_database(self.engine, db_path=self.db_path)
        await self.seed_default_profile()

    async def seed_default_profile(self, user_name: Optional[str] = None) -> None:
        """
        Seeds default developer profile and system environment facts if not already present.
        Ensures user identity and system context are persisted.
        """
        import getpass
        import os

        sys_user = os.environ.get("USER") or getpass.getuser()
        if not user_name:
            if sys_user.lower() == "kartikgrover":
                user_name = "Kartik Grover"
            else:
                user_name = sys_user.replace("_", " ").replace(".", " ").title()

        try:
            async with async_session_scope(self.session_factory) as session:
                stmt = select(User).where(User.username == sys_user)
                existing_user = (await session.execute(stmt)).scalar_one_or_none()
                if not existing_user:
                    session.add(
                        User(
                            username=sys_user,
                            display_name=user_name,
                            profile_data={
                                "desktop": "Hyprland",
                                "audio": "PipeWire",
                                "os": "Linux",
                            },
                        )
                    )
        except Exception:
            pass

        default_facts = {
            "user_name": user_name,
            "system_username": sys_user,
            "operating_system": "Linux (Arch Linux)",
            "desktop_environment": "Hyprland on Wayland",
            "audio_system": "PipeWire (wpctl)",
            "assistant_role": "Astra 2.0 Personal AI Operating Assistant",
            "assistant_name": "Astra",
            "preferred_workspace": "/home/kartikgrover/Desktop/Astra",
        }

        for k, v in default_facts.items():
            existing = await self.get_profile(k)
            if not existing:
                await self.set_profile(k, v)

    # --- Core Fact Storage & Retrieval ---

    async def remember_fact(
        self,
        category: str,
        key: str,
        content: str,
        context_tags: Optional[List[str]] = None,
        importance: float = 1.0,
        custom_vector: Optional[List[float]] = None,
    ) -> MemoryFact:
        """
        Stores or updates a memory fact in the relational database,
        synchronizing both the FTS5 text index and the vector embeddings store.
        """
        tags = context_tags or []
        now = datetime.now(timezone.utc)

        async with async_session_scope(self.session_factory) as session:
            # Check if fact with identical category & key already exists
            stmt = select(MemoryFact).where(
                MemoryFact.category == category,
                MemoryFact.key == key,
            )
            existing = (await session.execute(stmt)).scalar_one_or_none()

            if existing:
                existing.content = content
                existing.context_tags = tags
                existing.importance = importance
                existing.last_accessed_at = now
                fact = existing
            else:
                fact = MemoryFact(
                    category=category,
                    key=key,
                    content=content,
                    context_tags=tags,
                    importance=importance,
                    last_accessed_at=now,
                    created_at=now,
                )
                session.add(fact)
            await session.flush()
            fact_id = fact.id

        # Update vector store
        vector = custom_vector or generate_deterministic_embedding(f"{key} {content} {' '.join(tags)}")
        is_memory = str(self.db_path) in (":memory:", "sqlite:///:memory:")
        conn_path = ":memory:" if is_memory else str(self.db_path)

        async with aiosqlite.connect(conn_path) as raw_conn:
            await upsert_fact_vector(raw_conn, fact_id, vector)

        return fact

    async def get_fact(self, fact_id: str) -> Optional[MemoryFact]:
        """Retrieves a single memory fact by UUID."""
        async with async_session_scope(self.session_factory) as session:
            stmt = select(MemoryFact).where(MemoryFact.id == fact_id)
            return (await session.execute(stmt)).scalar_one_or_none()

    async def get_fact_by_key(self, category: str, key: str) -> Optional[MemoryFact]:
        """Retrieves a single memory fact by category and key."""
        async with async_session_scope(self.session_factory) as session:
            stmt = select(MemoryFact).where(
                MemoryFact.category == category,
                MemoryFact.key == key,
            )
            return (await session.execute(stmt)).scalar_one_or_none()

    async def recall_facts(
        self,
        query: str,
        category: Optional[str] = None,
        limit: int = 10,
        decay_weight: float = 0.10,
        fts_weight: float = 0.45,
        vec_weight: float = 0.45,
        min_score: float = 0.0,
        touch_access: bool = True,
    ) -> List[MemorySearchResult]:
        """
        Executes hybrid memory search combining BM25 keyword matching,
        KNN vector similarity, and temporal recency decay.
        """
        is_memory = str(self.db_path) in (":memory:", "sqlite:///:memory:")
        conn_path = ":memory:" if is_memory else str(self.db_path)

        # 1. Full-text search (BM25)
        fts_scores: Dict[str, float] = {}
        async with aiosqlite.connect(conn_path) as raw_conn:
            fts_matches = await search_memory_facts_fts(raw_conn, query, category=category, limit=limit * 2)
            for fid, score in fts_matches:
                fts_scores[fid] = score

        # 2. Vector search (KNN)
        vec_scores: Dict[str, float] = {}
        query_vec = generate_deterministic_embedding(query)
        async with aiosqlite.connect(conn_path) as raw_conn:
            vec_matches = await search_facts_knn(raw_conn, query_vec, limit=limit * 2)
            for fid, score in vec_matches:
                vec_scores[fid] = score

        # Union of candidate IDs
        candidate_ids = set(fts_scores.keys()) | set(vec_scores.keys())
        if not candidate_ids:
            # Fallback: if query is empty or no match, fetch recent facts in category
            async with async_session_scope(self.session_factory) as session:
                stmt = select(MemoryFact)
                if category:
                    stmt = stmt.where(MemoryFact.category == category)
                stmt = stmt.order_by(MemoryFact.last_accessed_at.desc()).limit(limit)
                candidates = list((await session.execute(stmt)).scalars().all())
        else:
            async with async_session_scope(self.session_factory) as session:
                stmt = select(MemoryFact).where(MemoryFact.id.in_(candidate_ids))
                if category:
                    stmt = stmt.where(MemoryFact.category == category)
                candidates = list((await session.execute(stmt)).scalars().all())

        now = datetime.now(timezone.utc)
        results: List[MemorySearchResult] = []
        accessed_ids = []

        for fact in candidates:
            bm25 = fts_scores.get(fact.id, 0.0)
            vec = vec_scores.get(fact.id, 0.0)

            # Calculate temporal decay: e^(-lambda * delta_days)
            last_accessed = fact.last_accessed_at
            if last_accessed.tzinfo is None:
                last_accessed = last_accessed.replace(tzinfo=timezone.utc)
            delta_days = max(0.0, (now - last_accessed).total_seconds() / 86400.0)

            # Permanent tiers (profile, long_term, notes) do not decay
            if fact.category in ("profile", "long_term", "notes"):
                decayed_importance = fact.importance
            else:
                decayed_importance = fact.importance * math.exp(-self.decay_rate * delta_days)

            # Hybrid score formula
            final_score = (
                (fts_weight * bm25)
                + (vec_weight * vec)
                + (decay_weight * min(1.0, decayed_importance))
            )

            results.append(
                MemorySearchResult(
                    fact_id=fact.id,
                    category=fact.category,
                    key=fact.key,
                    content=fact.content,
                    context_tags=fact.context_tags or [],
                    importance=fact.importance,
                    access_count=fact.access_count,
                    last_accessed_at=fact.last_accessed_at,
                    created_at=fact.created_at,
                    score=final_score,
                    bm25_score=bm25,
                    vector_score=vec,
                    decayed_importance=decayed_importance,
                )
            )
            accessed_ids.append(fact.id)

        # Sort descending by final hybrid score
        results.sort(key=lambda r: r.score, reverse=True)
        if min_score > 0.0:
            results = [r for r in results if r.score >= min_score]
        top_results = results[:limit]

        # Update access timestamp and count if requested
        if touch_access and top_results:
            top_ids = [r.fact_id for r in top_results]
            async with async_session_scope(self.session_factory) as session:
                stmt = (
                    update(MemoryFact)
                    .where(MemoryFact.id.in_(top_ids))
                    .values(
                        access_count=MemoryFact.access_count + 1,
                        last_accessed_at=now,
                    )
                )
                await session.execute(stmt)

        return top_results

    # --- Convenience Tier Methods ---

    async def set_profile(self, key: str, value: str) -> MemoryFact:
        """Sets a permanent developer persona or preference fact."""
        return await self.remember_fact(category="profile", key=key, content=value, importance=2.0)

    async def get_profile(self, key: str) -> Optional[str]:
        """Retrieves a profile preference."""
        fact = await self.get_fact_by_key("profile", key)
        return fact.content if fact else None

    async def get_profile_facts(self) -> List[MemoryFact]:
        """Retrieves all permanent developer profile facts for system grounding."""
        async with async_session_scope(self.session_factory) as session:
            stmt = select(MemoryFact).where(MemoryFact.category == "profile").order_by(MemoryFact.key)
            return list((await session.execute(stmt)).scalars().all())

    async def add_working_context(self, key: str, value: str) -> MemoryFact:
        """Sets an ephemeral session context fact."""
        return await self.remember_fact(category="working", key=key, content=value, importance=0.8)

    async def get_working_context(self, key: str) -> Optional[str]:
        """Retrieves working session context."""
        fact = await self.get_fact_by_key("working", key)
        return fact.content if fact else None

    async def clear_working_memory(self) -> int:
        """Flushes all facts in the working memory tier."""
        async with async_session_scope(self.session_factory) as session:
            stmt = select(MemoryFact.id).where(MemoryFact.category == "working")
            ids = list((await session.execute(stmt)).scalars().all())

            del_stmt = delete(MemoryFact).where(MemoryFact.category == "working")
            await session.execute(del_stmt)

        is_memory = str(self.db_path) in (":memory:", "sqlite:///:memory:")
        conn_path = ":memory:" if is_memory else str(self.db_path)
        async with aiosqlite.connect(conn_path) as raw_conn:
            for fid in ids:
                await delete_fact_vector(raw_conn, fid)

        return len(ids)

    # --- Right to be Forgotten & Consolidation ---

    async def forget_topic(self, topic: str) -> int:
        """
        'Right to be Forgotten': Bulk removes all memory facts associated with a topic,
        project name, or keyword across categories, keys, and context tags.
        """
        topic_lower = topic.lower().strip()
        async with async_session_scope(self.session_factory) as session:
            stmt = select(MemoryFact)
            facts = list((await session.execute(stmt)).scalars().all())

            to_delete_ids = []
            for f in facts:
                in_key = topic_lower in f.key.lower()
                in_content = topic_lower in f.content.lower()
                in_tags = any(topic_lower in tag.lower() for tag in (f.context_tags or []))
                if in_key or in_content or in_tags:
                    to_delete_ids.append(f.id)

            if to_delete_ids:
                del_stmt = delete(MemoryFact).where(MemoryFact.id.in_(to_delete_ids))
                await session.execute(del_stmt)

        # Remove from vector index
        is_memory = str(self.db_path) in (":memory:", "sqlite:///:memory:")
        conn_path = ":memory:" if is_memory else str(self.db_path)
        async with aiosqlite.connect(conn_path) as raw_conn:
            for fid in to_delete_ids:
                await delete_fact_vector(raw_conn, fid)

        return len(to_delete_ids)

    async def prune_decayed_facts(self, min_importance_threshold: float = 0.15, max_age_days: int = 30) -> int:
        """
        Consolidation and garbage collection:
        Deletes old, unaccessed facts whose decayed importance has fallen below the threshold.
        Never prunes profile or long_term memory facts.
        """
        now = datetime.now(timezone.utc)
        async with async_session_scope(self.session_factory) as session:
            stmt = select(MemoryFact).where(
                MemoryFact.category.notin_(["profile", "long_term", "notes"])
            )
            facts = list((await session.execute(stmt)).scalars().all())

            prune_ids = []
            for f in facts:
                last_accessed = f.last_accessed_at
                if last_accessed.tzinfo is None:
                    last_accessed = last_accessed.replace(tzinfo=timezone.utc)
                delta_days = (now - last_accessed).total_seconds() / 86400.0

                decayed = f.importance * math.exp(-self.decay_rate * delta_days)
                if delta_days >= max_age_days or decayed < min_importance_threshold:
                    prune_ids.append(f.id)

            if prune_ids:
                await session.execute(delete(MemoryFact).where(MemoryFact.id.in_(prune_ids)))

        is_memory = str(self.db_path) in (":memory:", "sqlite:///:memory:")
        conn_path = ":memory:" if is_memory else str(self.db_path)
        async with aiosqlite.connect(conn_path) as raw_conn:
            for fid in prune_ids:
                await delete_fact_vector(raw_conn, fid)

        return len(prune_ids)

    # --- Personal Notes & Explicit Memory Modification ---

    async def update_memory(
        self,
        key_or_id: str,
        content: str,
        category: Optional[str] = None,
        tags: Optional[List[str]] = None,
        importance: Optional[float] = None,
    ) -> Optional[MemoryFact]:
        """
        Updates an existing memory's content, tags, or importance.
        Synchronizes both FTS text index and KNN vector embedding.
        """
        now = datetime.now(timezone.utc)
        async with async_session_scope(self.session_factory) as session:
            # Try searching by UUID first
            stmt = select(MemoryFact).where(MemoryFact.id == key_or_id)
            fact = (await session.execute(stmt)).scalar_one_or_none()

            # If not found by UUID, search by key (and category if provided)
            if not fact:
                stmt = select(MemoryFact).where(MemoryFact.key == key_or_id)
                if category:
                    stmt = stmt.where(MemoryFact.category == category)
                fact = (await session.execute(stmt)).scalar_one_or_none()

            if not fact:
                return None

            fact.content = content
            if tags is not None:
                fact.context_tags = tags
            if importance is not None:
                fact.importance = importance
            if category:
                fact.category = category
            fact.last_accessed_at = now
            await session.flush()
            fact_id = fact.id
            key = fact.key
            all_tags = fact.context_tags or []

        # Update vector store
        vector = generate_deterministic_embedding(f"{key} {content} {' '.join(all_tags)}")
        is_memory = str(self.db_path) in (":memory:", "sqlite:///:memory:")
        conn_path = ":memory:" if is_memory else str(self.db_path)
        async with aiosqlite.connect(conn_path) as raw_conn:
            await upsert_fact_vector(raw_conn, fact_id, vector)

        return fact

    async def delete_memory(
        self,
        key: Optional[str] = None,
        fact_id: Optional[str] = None,
        category: Optional[str] = None,
    ) -> bool:
        """
        Deletes a specific memory fact by ID or key, clearing its vector embedding.
        """
        async with async_session_scope(self.session_factory) as session:
            if fact_id:
                stmt = select(MemoryFact).where(MemoryFact.id == fact_id)
            elif key:
                stmt = select(MemoryFact).where(MemoryFact.key == key)
                if category:
                    stmt = stmt.where(MemoryFact.category == category)
            else:
                return False

            fact = (await session.execute(stmt)).scalar_one_or_none()
            if not fact:
                return False

            fid = fact.id
            await session.execute(delete(MemoryFact).where(MemoryFact.id == fid))

        is_memory = str(self.db_path) in (":memory:", "sqlite:///:memory:")
        conn_path = ":memory:" if is_memory else str(self.db_path)
        async with aiosqlite.connect(conn_path) as raw_conn:
            await delete_fact_vector(raw_conn, fid)

        return True

    async def save_note(
        self,
        title: str,
        content: str,
        tags: Optional[List[str]] = None,
    ) -> MemoryFact:
        """
        Saves a personal note in the permanent 'notes' category.
        """
        note_tags = list(tags or [])
        if "note" not in note_tags:
            note_tags.append("note")
        return await self.remember_fact(
            category="notes",
            key=title,
            content=content,
            context_tags=note_tags,
            importance=1.5,
        )

    async def search_notes(self, query: str, limit: int = 10) -> List[MemorySearchResult]:
        """
        Searches user notes using hybrid BM25 + vector similarity.
        """
        return await self.recall_facts(query, category="notes", limit=limit)

    async def list_notes(self, limit: int = 20) -> List[Dict[str, Any]]:
        """
        Lists historical personal notes ordered by newest first.
        """
        async with async_session_scope(self.session_factory) as session:
            stmt = (
                select(MemoryFact)
                .where(MemoryFact.category == "notes")
                .order_by(MemoryFact.created_at.desc())
                .limit(limit)
            )
            notes = list((await session.execute(stmt)).scalars().all())
            return [n.to_dict() for n in notes]

    async def list_facts(self, category: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
        """
        Lists memories optionally filtered by category.
        """
        async with async_session_scope(self.session_factory) as session:
            stmt = select(MemoryFact)
            if category:
                stmt = stmt.where(MemoryFact.category == category)
            stmt = stmt.order_by(MemoryFact.last_accessed_at.desc()).limit(limit)
            facts = list((await session.execute(stmt)).scalars().all())
            return [f.to_dict() for f in facts]
