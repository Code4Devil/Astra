"""
Local In-Process Vector Embeddings Storage and KNN Search for Astra 2.0.

Leverages `sqlite-vec` (vec0 virtual table) for high-performance 384-dimensional
vector retrieval, with pure-Python cosine similarity fallback.
"""

from __future__ import annotations

import hashlib
import logging
import math
import struct
from typing import Dict, List, Optional, Tuple
import aiosqlite

logger = logging.getLogger("astra.database.vector")

DEFAULT_EMBEDDING_DIM = 384


def pack_embedding(vector: List[float]) -> bytes:
    """Serializes a float list to 32-bit float raw bytes."""
    return struct.pack(f"{len(vector)}f", *vector)


def unpack_embedding(raw: bytes, dim: int = DEFAULT_EMBEDDING_DIM) -> List[float]:
    """Deserializes 32-bit float raw bytes into a float list."""
    return list(struct.unpack(f"{dim}f", raw))


def cosine_similarity(v1: List[float], v2: List[float]) -> float:
    """Calculates cosine similarity between two float vectors."""
    dot = sum(a * b for a, b in zip(v1, v2))
    norm1 = math.sqrt(sum(a * a for a in v1))
    norm2 = math.sqrt(sum(b * b for b in v2))
    if norm1 == 0 or norm2 == 0:
        return 0.0
    return max(-1.0, min(1.0, dot / (norm1 * norm2)))


def generate_deterministic_embedding(text: str, dim: int = DEFAULT_EMBEDDING_DIM) -> List[float]:
    """
    Generates a deterministic, normalized 384-dimensional vector from input text
    using feature hashing. Used for offline testing and deterministic semantic testing
    without external network/API dependencies.
    """
    vector = [0.0] * dim
    words = text.lower().split()
    if not words:
        return vector

    for word in words:
        # Hash each word into 3 bucket positions with signed weights
        h = int(hashlib.md5(word.encode("utf-8")).hexdigest(), 16)
        for i in range(3):
            idx = (h >> (i * 8)) % dim
            sign = 1.0 if (h >> (i * 8 + 4)) % 2 == 0 else -1.0
            vector[idx] += sign

    # L2 normalize
    norm = math.sqrt(sum(x * x for x in vector))
    if norm > 0:
        vector = [x / norm for x in vector]
    return vector


# Fallback in-memory cache if sqlite_vec cannot be loaded on a connection
_FALLBACK_VECTOR_STORE: Dict[str, List[float]] = {}


async def init_vector_table(connection: aiosqlite.Connection) -> bool:
    """
    Creates the sqlite-vec virtual table `memory_facts_vec` if extension is available.
    Returns True if sqlite-vec is active, False if falling back to pure-Python search.
    """
    try:
        await connection.execute(
            f"CREATE VIRTUAL TABLE IF NOT EXISTS memory_facts_vec USING vec0("
            f"fact_id text partition key, "
            f"embedding float[{DEFAULT_EMBEDDING_DIM}]"
            f");"
        )
        await connection.commit()
        logger.info("Initialized sqlite-vec memory_facts_vec virtual table (dim=%d).", DEFAULT_EMBEDDING_DIM)
        return True
    except Exception as exc:
        logger.warning(
            "sqlite-vec not available or failed to initialize: %s. Using in-memory fallback vector store.",
            exc,
        )
        return False


async def upsert_fact_vector(
    connection: aiosqlite.Connection,
    fact_id: str,
    vector: List[float],
) -> None:
    """Stores or replaces a fact vector embedding."""
    _FALLBACK_VECTOR_STORE[fact_id] = vector
    try:
        raw = pack_embedding(vector)
        # Delete existing row if present then insert
        await connection.execute("DELETE FROM memory_facts_vec WHERE fact_id = ?", (fact_id,))
        await connection.execute(
            "INSERT INTO memory_facts_vec(fact_id, embedding) VALUES (?, ?)",
            (fact_id, raw),
        )
        await connection.commit()
    except Exception as exc:
        logger.debug("Writing to memory_facts_vec failed (%s); stored in fallback.", exc)


async def delete_fact_vector(connection: aiosqlite.Connection, fact_id: str) -> None:
    """Removes a vector embedding for a given fact ID."""
    _FALLBACK_VECTOR_STORE.pop(fact_id, None)
    try:
        await connection.execute("DELETE FROM memory_facts_vec WHERE fact_id = ?", (fact_id,))
        await connection.commit()
    except Exception:
        pass


async def search_facts_knn(
    connection: aiosqlite.Connection,
    query_vector: List[float],
    limit: int = 20,
) -> List[Tuple[str, float]]:
    """
    Performs k-nearest neighbors (KNN) vector search.
    Returns a list of (fact_id, similarity) tuples sorted descending by similarity [0.0 to 1.0].
    """
    try:
        raw_query = pack_embedding(query_vector)
        cursor = await connection.execute(
            """
            SELECT fact_id, distance
            FROM memory_facts_vec
            WHERE embedding MATCH ? AND k = ?
            """,
            (raw_query, limit),
        )
        rows = await cursor.fetchall()
        await cursor.close()

        if rows:
            results = []
            for fact_id, dist in rows:
                # Convert L2 distance to similarity score in [0.0, 1.0]
                similarity = 1.0 / (1.0 + float(dist))
                results.append((fact_id, similarity))
            return results
    except Exception as exc:
        logger.debug("sqlite-vec search failed (%s), running fallback similarity search.", exc)

    # Pure-Python fallback using stored vectors
    scored = []
    for fact_id, stored_vec in _FALLBACK_VECTOR_STORE.items():
        sim = cosine_similarity(query_vector, stored_vec)
        # Normalize [-1.0, 1.0] to [0.0, 1.0]
        norm_sim = max(0.0, (sim + 1.0) / 2.0)
        scored.append((fact_id, norm_sim))

    scored.sort(key=lambda x: x[1], reverse=True)
    return scored[:limit]
