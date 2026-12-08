"""
SQLite Online Hot Backup and Retention Rotation for Astra 2.0.

Captures consistent point-in-time snapshots of the database without blocking
active concurrent readers or writers using the SQLite Online Backup API.
"""

from __future__ import annotations

from datetime import datetime, timezone
import logging
from pathlib import Path
import sqlite3
from typing import List, Optional

from astra.config.xdg import get_data_dir

logger = logging.getLogger("astra.database.backup")


def get_default_backup_dir() -> Path:
    """Returns the canonical directory for database backups ($XDG_DATA_HOME/astra/backups)."""
    bdir = get_data_dir() / "backups"
    bdir.mkdir(parents=True, exist_ok=True)
    return bdir


def backup_database(
    source_db_path: Path,
    backup_dir: Optional[Path] = None,
) -> Path:
    """
    Executes an atomic online hot backup of the source SQLite database.

    :param source_db_path: Path to the active database file (e.g. astra.db).
    :param backup_dir: Target directory to store snapshot (defaults to $XDG_DATA_HOME/astra/backups).
    :return: Path to the generated snapshot file.
    """
    target_dir = backup_dir or get_default_backup_dir()
    target_dir.mkdir(parents=True, exist_ok=True)

    timestamp_str = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    target_file = target_dir / f"astra_backup_{timestamp_str}.db"

    logger.info("Starting online database backup from %s to %s...", source_db_path, target_file)

    if not source_db_path.exists():
        raise FileNotFoundError(f"Source database file does not exist: {source_db_path}")

    # Use SQLite Online Backup API
    src_conn = sqlite3.connect(str(source_db_path), timeout=10.0)
    dst_conn = sqlite3.connect(str(target_file))

    try:
        with dst_conn:
            src_conn.backup(dst_conn, pages=100, sleep=0.01)
        logger.info("Online database backup completed successfully: %s", target_file)
    finally:
        dst_conn.close()
        src_conn.close()

    return target_file


def rotate_backups(backup_dir: Optional[Path] = None, max_keep: int = 7) -> List[Path]:
    """
    Prunes older database backup files exceeding the max_keep threshold.

    :return: List of pruned backup file paths.
    """
    bdir = backup_dir or get_default_backup_dir()
    if not bdir.exists():
        return []

    backups = sorted(
        bdir.glob("astra_backup_*.db"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )

    pruned: List[Path] = []
    if len(backups) > max_keep:
        to_delete = backups[max_keep:]
        for f in to_delete:
            try:
                f.unlink()
                pruned.append(f)
                logger.info("Rotated out old backup: %s", f.name)
            except OSError as exc:
                logger.warning("Could not delete old backup %s: %s", f, exc)

    return pruned
