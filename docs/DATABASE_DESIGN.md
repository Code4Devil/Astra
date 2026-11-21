# Astra 2.0 — Database Architecture & Schema Design

## 1. Database Engine & Connection Strategy

Astra 2.0 utilizes **SQLite (version 3.40+)** with **SQLAlchemy 2.0 (AsyncIO)** as its single, local, embedded relational database.

### 1.1 PRAGMA Configuration & Concurrency
SQLite is configured with high-performance concurrent settings:
```sql
PRAGMA journal_mode = WAL;          -- Concurrent readers with one writer
PRAGMA synchronous = NORMAL;        -- Safe against crash, minimal fsync overhead
PRAGMA busy_timeout = 5000;         -- 5-second wait before SQLITE_BUSY
PRAGMA foreign_keys = ON;           -- Enforce relational integrity
PRAGMA temp_store = MEMORY;         -- In-memory temporary tables and indexes
PRAGMA cache_size = -64000;         -- 64MB memory page cache
```

### 1.2 Storage Location
The primary database file resides at:
`$XDG_DATA_HOME/astra/astra.db` (Default: `~/.local/share/astra/astra.db`).

---

## 2. Relational Schema & SQLAlchemy 2.0 Models

```
┌─────────────────┐       ┌─────────────────┐       ┌─────────────────┐
│     users       │       │    projects     │       │     tasks       │
├─────────────────┤       ├─────────────────┤       ├─────────────────┤
│ id (PK)         │◄──┐   │ id (PK)         │◄──┐   │ id (PK)         │
│ username        │   └───│ user_id (FK)    │   └───│ project_id (FK) │
│ display_name    │       │ name            │       │ title           │
│ preferences     │       │ root_path       │       │ status          │
│ created_at      │       │ git_remote      │       │ priority        │
└─────────────────┘       │ status          │       │ dependencies    │
                          └─────────────────┘       │ created_at      │
                                                    └─────────────────┘

┌─────────────────┐       ┌─────────────────┐       ┌─────────────────┐
│  memory_facts   │       │    reminders    │       │   audit_logs    │
├─────────────────┤       ├─────────────────┤       ├─────────────────┤
│ id (PK)         │       │ id (PK)         │       │ id (PK)         │
│ category        │       │ user_id (FK)    │       │ tool_name       │
│ key             │       │ title           │       │ action_type     │
│ content         │       │ cron_expression │       │ parameters      │
│ embedding (vec) │       │ due_at          │       │ security_tier   │
│ importance      │       │ is_completed    │       │ approved_by     │
│ access_count    │       │ next_trigger_at │       │ execution_ms    │
│ created_at      │       │ created_at      │       │ timestamp       │
└─────────────────┘       └─────────────────┘       └─────────────────┘
```

### 2.1 Core SQLAlchemy 2.0 Declarative Definitions

```python
from datetime import datetime, timezone
import uuid
from typing import Optional, List, Dict, Any
from sqlalchemy import String, Integer, Float, Boolean, Text, ForeignKey, JSON, Index, DateTime
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

class Base(DeclarativeBase):
    pass

class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    username: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(128), nullable=False)
    profile_data: Mapped[Dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), onupdate=lambda: datetime.now(timezone.utc), default=lambda: datetime.now(timezone.utc))

    projects: Mapped[List["Project"]] = relationship("Project", back_populates="user", cascade="all, delete-orphan")
    reminders: Mapped[List["Reminder"]] = relationship("Reminder", back_populates="user", cascade="all, delete-orphan")

class Project(Base):
    __tablename__ = "projects"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text)
    root_path: Mapped[Optional[str]] = mapped_column(String(512))
    git_remote: Mapped[Optional[str]] = mapped_column(String(256))
    status: Mapped[str] = mapped_column(String(32), default="active")  # active, archived, completed, on_hold
    metadata_json: Mapped[Dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), onupdate=lambda: datetime.now(timezone.utc), default=lambda: datetime.now(timezone.utc))

    user: Mapped["User"] = relationship("User", back_populates="projects")
    tasks: Mapped[List["Task"]] = relationship("Task", back_populates="project", cascade="all, delete-orphan")

    __table_args__ = (Index("idx_projects_user_name", "user_id", "name"),)

class Task(Base):
    __tablename__ = "tasks"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    project_id: Mapped[str] = mapped_column(String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    title: Mapped[str] = mapped_column(String(256), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(32), default="pending")  # pending, in_progress, completed, blocked, cancelled
    priority: Mapped[int] = mapped_column(Integer, default=1)  # 0: Low, 1: Normal, 2: High, 3: Critical
    dependencies: Mapped[List[str]] = mapped_column(JSON, default=list)  # List of Task IDs
    assigned_tool: Mapped[Optional[str]] = mapped_column(String(64))
    execution_result: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    project: Mapped["Project"] = relationship("Project", back_populates="tasks")

    __table_args__ = (
        Index("idx_tasks_project_status", "project_id", "status"),
        Index("idx_tasks_priority", "priority"),
    )

class MemoryFact(Base):
    __tablename__ = "memory_facts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    category: Mapped[str] = mapped_column(String(64), nullable=False)  # profile, working, project, long_term, execution
    key: Mapped[str] = mapped_column(String(128), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    context_tags: Mapped[List[str]] = mapped_column(JSON, default=list)
    importance: Mapped[float] = mapped_column(Float, default=1.0)  # Decay weight multiplier
    access_count: Mapped[int] = mapped_column(Integer, default=0)
    last_accessed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

    __table_args__ = (
        Index("idx_memories_cat_key", "category", "key"),
        Index("idx_memories_importance", "importance"),
    )

class Reminder(Base):
    __tablename__ = "reminders"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    title: Mapped[str] = mapped_column(String(256), nullable=False)
    notes: Mapped[Optional[str]] = mapped_column(Text)
    cron_expression: Mapped[Optional[str]] = mapped_column(String(64))  # E.g. '0 9 * * 1-5'
    due_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    is_completed: Mapped[bool] = mapped_column(Boolean, default=False)
    next_trigger_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

    user: Mapped["User"] = relationship("User", back_populates="reminders")

    __table_args__ = (Index("idx_reminders_trigger", "is_completed", "next_trigger_at"),)

class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    tool_name: Mapped[str] = mapped_column(String(64), nullable=False)
    action_type: Mapped[str] = mapped_column(String(64), nullable=False)
    security_tier: Mapped[int] = mapped_column(Integer, nullable=False)  # 0, 1, 2
    parameters_redacted: Mapped[Dict[str, Any]] = mapped_column(JSON, nullable=False)
    approved_by: Mapped[str] = mapped_column(String(64), nullable=False)  # policy_auto, human_confirm, denied
    execution_status: Mapped[str] = mapped_column(String(32), nullable=False)  # success, failed, aborted
    execution_time_ms: Mapped[float] = mapped_column(Float, nullable=False)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

    __table_args__ = (
        Index("idx_audit_timestamp", "timestamp"),
        Index("idx_audit_tool", "tool_name"),
    )
```

---

## 3. Search & Retrieval Architecture (FTS5 + sqlite-vec)

Astra 2.0 implements hybrid keyword-plus-vector memory search directly within SQLite.

### 3.1 Full-Text Search (FTS5)
For deterministic keyword queries and exact code symbol matches:
```sql
CREATE VIRTUAL TABLE IF NOT EXISTS memory_facts_fts USING fts5(
    key,
    content,
    context_tags,
    content='memory_facts',
    content_rowid='rowid'
);

-- Triggers keep FTS5 synchronized with memory_facts
CREATE TRIGGER IF NOT EXISTS memory_facts_ai AFTER INSERT ON memory_facts BEGIN
    INSERT INTO memory_facts_fts(rowid, key, content, context_tags) 
    VALUES (new.rowid, new.key, new.content, json_extract(new.context_tags, '$'));
END;

CREATE TRIGGER IF NOT EXISTS memory_facts_ad AFTER DELETE ON memory_facts BEGIN
    INSERT INTO memory_facts_fts(memory_facts_fts, rowid, key, content, context_tags) 
    VALUES ('delete', old.rowid, old.key, old.content, json_extract(old.context_tags, '$'));
END;
```

### 3.2 Semantic Vector Search Evaluation (`sqlite-vec`)
Instead of deploying ChromaDB (which requires an external service or heavy C++ bindings), Astra evaluates `sqlite-vec`:
* **Embedded & In-Process:** Runs as a standard C SQLite extension loaded via `connection.enable_load_extension("vec0")`.
* **Dimension & Quantization:** Stores 384-dimensional embeddings (from local sentence-transformers, e.g. `all-MiniLM-L6-v2`) or 1536-dimensional embeddings (OpenAI `text-embedding-3-small`).
* **Combined Retrieval Pipeline:**
  $$\text{Score} = 0.45 \times \text{FTS5\_BM25} + 0.45 \times \text{CosineSimilarity} + 0.10 \times \text{Importance}$$

---

## 4. Database Migration Strategy (Alembic)

Database schema evolution is managed through **Alembic** using its AsyncIO driver (`aiosqlite`):
1. **Directory Structure:** Located in `src/astra/migrations/`.
2. **Auto-Generation:** Changes to SQLAlchemy models are detected via `alembic revision --autogenerate -m "description"`.
3. **Automated Daemon Check:** On daemon startup, `astra.core.lifecycle` executes pending migrations automatically:
   ```python
   from alembic.config import Config
   from alembic import command

   def run_migrations(db_url: str):
       alembic_cfg = Config("alembic.ini")
       alembic_cfg.set_main_option("sqlalchemy.url", db_url)
       command.upgrade(alembic_cfg, "head")
   ```
4. **Rollback Safety:** Every migration script must define both `upgrade()` and `downgrade()` functions.

---

## 5. Backup, Retention & Pruning Strategy

### 5.1 Online Hot Backups
SQLite provides an Online Backup API that captures a consistent snapshot without blocking active readers or writers:
* **Cadence:** Performed daily at 04:00 or at daemon clean shutdown.
* **Storage:** Kept in `$XDG_DATA_HOME/astra/backups/astra_YYYYMMDD_HHMMSS.db`.
* **Rotation Policy:** Retains the last 7 daily backups, 4 weekly backups, and 2 monthly backups. Older snapshots are atomically pruned.

### 5.2 Data Retention & Privacy Deletion ("Right to be Forgotten")
* **Working Memory:** Flushed automatically after 24 hours of inactivity or via API `/api/v2/memory/working/clear`.
* **Screen OCR Ephemeral Text:** Memory-only; TTL of 10 minutes. Never written to SQLite.
* **Audit Logs:** Retained for 90 days. Logs older than 90 days are archived to a compressed file (`audit_archive_*.json.gz`) or pruned per user policy.
* **Targeted Deletion:** Users can command: *"Astra, forget everything about project X"* or invoke `/api/v2/memory/forget?topic=project_x`, which cascades deletions across `memory_facts` and `projects`.
