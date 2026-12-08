"""
Async SQLAlchemy 2.0 Engine & SQLite Connection Lifecycle for Astra 2.0.

Configures:
- SQLite WAL mode and concurrency PRAGMAs
- Automatic load of `sqlite-vec` extension
- Schema initialization (tables, FTS5 virtual tables, triggers)
- Async sessionmaker and transaction scopes
"""

from __future__ import annotations

from contextlib import asynccontextmanager
import logging
from pathlib import Path
from typing import AsyncGenerator, Optional
import aiosqlite
from sqlalchemy import event
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from astra.config.settings import get_settings
from astra.config.xdg import get_runtime_dir
from astra.database.fts import init_fts
from astra.database.models import Base
from astra.database.vector import init_vector_table

logger = logging.getLogger("astra.database.engine")


def _resolve_safe_db_path(path: Path) -> Path:
    """Ensures parent directory is writable; falls back to runtime dir if read-only."""
    if str(path) in (":memory:", "sqlite:///:memory:"):
        return path
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        return path
    except (OSError, PermissionError):
        fallback = get_runtime_dir() / path.name
        try:
            fallback.parent.mkdir(parents=True, exist_ok=True)
        except (OSError, PermissionError):
            pass
        return fallback


def create_database_engine(
    db_path: Optional[Path] = None,
    echo: bool = False,
) -> AsyncEngine:
    """
    Constructs an asynchronous SQLAlchemy engine configured for SQLite with
    WAL mode, foreign key enforcement, and sqlite-vec extension support.
    """
    settings = get_settings()
    raw_path = db_path or settings.get_db_path()
    path = _resolve_safe_db_path(raw_path)
    is_memory = str(path) in (":memory:", "sqlite:///:memory:")

    if is_memory:
        url = "sqlite+aiosqlite:///:memory:"
    else:
        url = f"sqlite+aiosqlite:///{path}"

    engine = create_async_engine(
        url,
        echo=echo,
        connect_args={"timeout": 10.0},
    )

    # Configure SQLite PRAGMAs and extensions on raw dbapi connection
    @event.listens_for(engine.sync_engine, "connect")
    def _on_sqlite_connect(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys = ON;")
        cursor.execute("PRAGMA busy_timeout = 5000;")
        cursor.execute("PRAGMA temp_store = MEMORY;")
        cursor.execute("PRAGMA cache_size = -64000;")

        if not is_memory:
            cursor.execute("PRAGMA journal_mode = WAL;")
            cursor.execute("PRAGMA synchronous = NORMAL;")
        cursor.close()

        # Attempt to load sqlite-vec extension
        try:
            import sqlite_vec
            dbapi_connection.enable_load_extension(True)
            sqlite_vec.load(dbapi_connection)
            dbapi_connection.enable_load_extension(False)
        except Exception as exc:
            logger.debug("sqlite_vec could not be loaded on sync connection: %s", exc)

    return engine


def get_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """Returns a thread-safe asynchronous sessionmaker."""
    return async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )


@asynccontextmanager
async def async_session_scope(
    session_factory: async_sessionmaker[AsyncSession],
) -> AsyncGenerator[AsyncSession, None]:
    """Context manager providing an async transaction scope."""
    async with session_factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def init_database(engine: AsyncEngine, db_path: Optional[Path] = None) -> None:
    """
    Creates relational tables, FTS5 virtual tables, and sqlite-vec structures.
    """
    # 1. Create standard SQLAlchemy tables
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    logger.info("Created SQLAlchemy 2.0 relational schema.")

    # 2. Initialize FTS5 and sqlite-vec on an aiosqlite connection
    settings = get_settings()
    raw_path = db_path or settings.get_db_path()
    path = _resolve_safe_db_path(raw_path)
    is_memory = str(path) in (":memory:", "sqlite:///:memory:")

    conn_path = ":memory:" if is_memory else str(path)
    async with aiosqlite.connect(conn_path) as raw_conn:
        try:
            import sqlite_vec
            await raw_conn.enable_load_extension(True)
            await raw_conn.load_extension(sqlite_vec.loadable_path())
            await raw_conn.enable_load_extension(False)
        except Exception:
            pass

        # Setup FTS5 tables and sync triggers
        await init_fts(raw_conn)

        # Setup sqlite-vec virtual table
        await init_vector_table(raw_conn)
