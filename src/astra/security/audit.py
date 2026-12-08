"""
Immutable Security Audit Logger for Astra 2.0.

Records every tool call, parameter set (with sensitive data redaction),
security tier clearance, and execution outcome to the SQLite audit_logs table.
"""

from __future__ import annotations

from datetime import datetime, timezone
import logging
from typing import Any, Dict, Optional

try:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
    from astra.database.engine import async_session_scope
    from astra.database.models import AuditLog
except ImportError:
    AsyncSession = None  # type: ignore
    async_sessionmaker = None  # type: ignore
    async_session_scope = None  # type: ignore
    AuditLog = None  # type: ignore

logger = logging.getLogger("astra.security.audit")

SENSITIVE_PARAM_KEYS = {
    "password", "token", "secret", "api_key", "apikey", "auth",
    "private_key", "bearer", "authorization", "credentials"
}


def redact_sensitive_params(params: Dict[str, Any]) -> Dict[str, Any]:
    """Recursively masks sensitive tokens and credentials."""
    redacted = {}
    for k, v in params.items():
        k_lower = k.lower()
        if any(s in k_lower for s in SENSITIVE_PARAM_KEYS):
            redacted[k] = "***REDACTED***"
        elif isinstance(v, dict):
            redacted[k] = redact_sensitive_params(v)
        else:
            redacted[k] = v
    return redacted


class AuditLogger:
    """
    Appends immutable audit logs to SQLite.
    """

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]):
        self.session_factory = session_factory

    async def log_tool_execution(
        self,
        tool_name: str,
        action_type: str,
        security_tier: int,
        parameters: Dict[str, Any],
        approved_by: str,
        execution_status: str,
        execution_time_ms: float = 0.0,
    ) -> AuditLog:
        """Writes an audit trail record to the database."""
        clean_params = redact_sensitive_params(parameters)
        now = datetime.now(timezone.utc)

        log_entry = AuditLog(
            tool_name=tool_name,
            action_type=action_type,
            security_tier=security_tier,
            parameters_redacted=clean_params,
            approved_by=approved_by,
            execution_status=execution_status,
            execution_time_ms=execution_time_ms,
            timestamp=now,
        )

        async with async_session_scope(self.session_factory) as session:
            session.add(log_entry)
            await session.flush()

        logger.debug(
            "Logged audit record: tool=%s, action=%s, tier=%d, approved_by=%s, status=%s",
            tool_name,
            action_type,
            security_tier,
            approved_by,
            execution_status,
        )
        return log_entry
