"""
Astra 2.0 Security & Safety Architecture Package.
"""

from astra.security.gate import SecurityGate
from astra.security.gateway import (
    FORBIDDEN_ROOT_PREFIXES,
    PendingChallenge,
    SecurityGateway,
    validate_safe_path,
)
from astra.security.emergency_stop import EmergencyStopManager
from astra.security.audit import AuditLogger, redact_sensitive_params

__all__ = [
    "SecurityGate",
    "SecurityGateway",
    "PendingChallenge",
    "validate_safe_path",
    "FORBIDDEN_ROOT_PREFIXES",
    "EmergencyStopManager",
    "AuditLogger",
    "redact_sensitive_params",
]
