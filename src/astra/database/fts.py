"""
Full-Text Search (FTS5) Synchronization Triggers and Keyword Retrieval for Astra 2.0.

Maintains synchronized inverted text indexes for memory facts and tasks with BM25 ranking.
"""

from __future__ import annotations

import logging
from typing import List, Optional, Tuple
import aiosqlite

logger = logging.getLogger("astra.database.fts")

FTS_SCHEMA_SQL = """
-- 1. Full-text search index for 5-tier memory facts
CREATE VIRTUAL TABLE IF NOT EXISTS memory_facts_fts USING fts5(
    fact_id UNINDEXED,
    category,
    key,
    content,
    context_tags,
    tokenize = 'porter unicode61'
);

-- Triggers keeping memory_facts_fts synchronized with memory_facts
CREATE TRIGGER IF NOT EXISTS trg_mem_facts_ai AFTER INSERT ON memory_facts BEGIN
    INSERT INTO memory_facts_fts(fact_id, category, key, content, context_tags)
    VALUES (new.id, new.category, new.key, new.content, cast(new.context_tags as text));
END;

CREATE TRIGGER IF NOT EXISTS trg_mem_facts_au AFTER UPDATE ON memory_facts BEGIN
    DELETE FROM memory_facts_fts WHERE fact_id = old.id;
    INSERT INTO memory_facts_fts(fact_id, category, key, content, context_tags)
    VALUES (new.id, new.category, new.key, new.content, cast(new.context_tags as text));
END;

CREATE TRIGGER IF NOT EXISTS trg_mem_facts_ad AFTER DELETE ON memory_facts BEGIN
    DELETE FROM memory_facts_fts WHERE fact_id = old.id;
END;

-- 2. Full-text search index for project tasks
CREATE VIRTUAL TABLE IF NOT EXISTS tasks_fts USING fts5(
    task_id UNINDEXED,
    project_id UNINDEXED,
    title,
    description,
    tokenize = 'porter unicode61'
);

CREATE TRIGGER IF NOT EXISTS trg_tasks_ai AFTER INSERT ON tasks BEGIN
    INSERT INTO tasks_fts(task_id, project_id, title, description)
    VALUES (new.id, new.project_id, new.title, coalesce(new.description, ''));
END;

CREATE TRIGGER IF NOT EXISTS trg_tasks_au AFTER UPDATE ON tasks BEGIN
    DELETE FROM tasks_fts WHERE task_id = old.id;
    INSERT INTO tasks_fts(task_id, project_id, title, description)
    VALUES (new.id, new.project_id, new.title, coalesce(new.description, ''));
END;

CREATE TRIGGER IF NOT EXISTS trg_tasks_ad AFTER DELETE ON tasks BEGIN
    DELETE FROM tasks_fts WHERE task_id = old.id;
END;
"""


def _sanitize_fts_query(query: str) -> str:
    """
    Cleans raw user queries for FTS5 syntax, escaping special characters
    and converting words into prefix matches (e.g. 'pytest config' -> 'pytest* OR config*').
    """
    import re
    # Remove FTS5 control characters
    cleaned = re.sub(r'["*^():-]', ' ', query)
    tokens = [t.strip() for t in cleaned.split() if len(t.strip()) > 1]
    if not tokens:
        return ""
    # Prefix match with OR
    return " OR ".join(f'"{t}"*' for t in tokens)


async def init_fts(connection: aiosqlite.Connection) -> None:
    """Executes FTS5 table creations and trigger registrations on a raw aiosqlite connection."""
    try:
        await connection.executescript(FTS_SCHEMA_SQL)
        await connection.commit()
        logger.info("Initialized SQLite FTS5 virtual tables and sync triggers.")
    except Exception as exc:
        logger.error("Failed to initialize FTS5 tables: %s", exc)
        raise


async def search_memory_facts_fts(
    connection: aiosqlite.Connection,
    query: str,
    category: Optional[str] = None,
    limit: int = 20,
) -> List[Tuple[str, float]]:
    """
    Executes BM25-ranked full-text search across memory facts.

    :return: List of (fact_id, normalized_score) tuples where higher score is better.
    """
    fts_query = _sanitize_fts_query(query)
    if not fts_query:
        return []

    sql = """
        SELECT fact_id, bm25(memory_facts_fts) AS rank
        FROM memory_facts_fts
        WHERE memory_facts_fts MATCH ?
    """
    params: List[object] = [fts_query]

    if category:
        sql += " AND category = ?"
        params.append(category)

    sql += " ORDER BY rank LIMIT ?"
    params.append(limit)

    cursor = await connection.execute(sql, params)
    rows = await cursor.fetchall()
    await cursor.close()

    if not rows:
        return []

    # In SQLite FTS5, bm25() returns negative values where more negative is a better match.
    # We normalize to 0.0 - 1.0 where 1.0 is best.
    results: List[Tuple[str, float]] = []
    min_rank = min(row[1] for row in rows)  # e.g. -12.4
    for fact_id, rank in rows:
        # Normalize: if min_rank < 0, score = rank / min_rank (1.0 for best, down to ~0.1)
        if min_rank < 0:
            score = max(0.1, min(1.0, rank / min_rank))
        else:
            score = 1.0
        results.append((fact_id, score))

    return results
