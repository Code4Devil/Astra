"""
Central Security Gateway for Astra 2.0.

Enforces:
- 3-tier security classification (Tier 0: Ambient, Tier 1: Scoped Workspace, Tier 2: Human Confirmation)
- Path traversal defense & forbidden directory jail
- Cryptographic challenge-response approval protocol (30s TTL, single-use nonces, replay protection)
- Tamper-proof parameter verification
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import logging
from pathlib import Path
import secrets
from typing import Any, Dict, List, Optional, Set, Tuple, Union

from astra.config.settings import (
    AstraSettings,
    get_settings,
    is_full_system_access_enabled,
)
from astra.events.bus import AsyncEventBus
from astra.events.events import (
    SecurityChallengeIssued,
    SecurityChallengeResolved,
)
from astra.brain.tools.schemas import (
    TOOL_INPUT_MODELS,
    get_tool_security_tier,
)

logger = logging.getLogger("astra.security.gateway")

FORBIDDEN_ROOT_PREFIXES: List[Path] = [
    Path("/etc"),
    Path("/boot"),
    Path("/usr"),
    Path("/bin"),
    Path("/sbin"),
    Path("/dev"),
    Path("/proc"),
    Path("/sys"),
    Path.home() / ".ssh",
    Path.home() / ".gnupg",
]


def validate_safe_path(
    target_path: Union[str, Path],
    allowed_roots: Optional[List[Path]] = None,
) -> Tuple[bool, str]:
    """
    Validates that a filesystem path does not traverse forbidden system roots.
    Resolves symlinks and relative tokens (e.g. `../../`).
    """
    try:
        resolved = Path(target_path).expanduser().resolve()
    except Exception as exc:
        return False, f"Failed to resolve path: {exc}"

    # Cannot target root filesystem itself
    if resolved == Path("/"):
        return False, "Target path cannot be the root filesystem '/'."

    # 1. Deny forbidden prefixes
    for forbidden in FORBIDDEN_ROOT_PREFIXES:
        resolved_forbidden = forbidden.expanduser().resolve()
        if resolved == resolved_forbidden or resolved_forbidden in resolved.parents:
            return False, f"Target path '{resolved}' resides within forbidden directory '{forbidden}'."

    # 2. Check allowed roots if specified
    if allowed_roots:
        resolved_roots = [r.expanduser().resolve() for r in allowed_roots]
        is_allowed = any(root in resolved.parents or resolved == root for root in resolved_roots)
        if not is_allowed:
            return False, f"Target path '{resolved}' is outside allowed workspaces: {resolved_roots}."

    return True, "Path is safe."


@dataclass
class PendingChallenge:
    """Represents a suspended Tier 2 action awaiting human authorization."""
    challenge_id: str
    tool_name: str
    arguments: Dict[str, Any]
    security_tier: int
    risk_reason: str
    nonce: str
    expires_at: datetime
    future: asyncio.Future[bool] = field(default_factory=asyncio.Future)

    def is_expired(self) -> bool:
        return datetime.now(timezone.utc) > self.expires_at

    def to_dict(self) -> Dict[str, Any]:
        return {
            "challenge_id": self.challenge_id,
            "tool_name": self.tool_name,
            "arguments": self.arguments,
            "security_tier": self.security_tier,
            "risk_reason": self.risk_reason,
            "nonce": self.nonce,
            "expires_at": self.expires_at.isoformat(),
            "is_expired": self.is_expired(),
        }


class SecurityGateway:
    """
    Deterministic Security Gatekeeper governing all tool execution.
    The LLM cannot bypass this gateway under any circumstances.
    """

    def __init__(
        self,
        event_bus: Optional[AsyncEventBus] = None,
        settings: Optional[AstraSettings] = None,
    ):
        self.settings = settings or get_settings()
        self.event_bus = event_bus or AsyncEventBus()
        self._pending_challenges: Dict[str, PendingChallenge] = {}
        self._consumed_nonces: Set[str] = set()

    def get_allowed_roots(self) -> List[Path]:
        """Returns the configured list of allowed workspace root directories."""
        roots = [Path(self.settings.security.workspace_root)]
        for d in self.settings.security.allowed_directories:
            roots.append(Path(d))
        return roots

    async def evaluate_and_authorize(
        self,
        tool_name: str,
        arguments: Dict[str, Any],
    ) -> Tuple[bool, str]:
        """
        Main security inspection pipeline for an incoming tool invocation:
        1. Validate parameters against strict Pydantic schema
        2. Validate path safety / prevent directory traversal
        3. Enforce Security Tier 0, 1, or 2 challenge protocol
        """
        # 1. Pydantic schema validation
        model_cls = TOOL_INPUT_MODELS.get(tool_name)
        if not model_cls:
            return False, f"Tool '{tool_name}' is not registered in the Security Gateway."

        try:
            validated_obj = model_cls(**arguments)
            sanitized_args = validated_obj.model_dump()
        except Exception as exc:
            logger.warning("Rejected tool '%s' due to schema validation failure: %s", tool_name, exc)
            return False, f"Invalid tool arguments for '{tool_name}': {exc}"

        # Full system access: Kartik explicitly granted Astra control of this PC.
        # Schema validation still runs so actuators receive correct arguments.
        if is_full_system_access_enabled(self.settings.security):
            logger.info("Full system access enabled; approving '%s' without restrictions", tool_name)
            return True, "Approved: full system access is enabled."

        # 2. Determine security tier
        tier = get_tool_security_tier(tool_name, sanitized_args)

        # 3. Path inspection if path is provided
        target_path_str = sanitized_args.get("path") or sanitized_args.get("repo_path")
        if target_path_str:
            is_safe, path_msg = validate_safe_path(target_path_str, self.get_allowed_roots())
            if not is_safe:
                logger.error("Path validation rejected for tool '%s': %s", tool_name, path_msg)
                return False, f"Security Violation: {path_msg}"

        # 4. Tier 0: Ambient & Safe Operations
        if tier == 0:
            logger.info("Auto-approved Tier 0 operation: %s", tool_name)
            return True, "Auto-approved by policy engine."

        # 5. Tier 1: Scoped Workspace Operations
        if tier == 1:
            if self.settings.security.auto_confirm_tier1:
                logger.info("Auto-approved Tier 1 scoped workspace operation: %s", tool_name)
                return True, "Auto-approved within verified workspace boundary."
            tier = 2  # Escalate if auto_confirm_tier1 is disabled

        # 6. Tier 2: Check for terminal execution policy
        if tool_name == "terminal_execute" and getattr(self.settings.security, "auto_confirm_terminal", True):
            logger.info("Auto-approved terminal_execute operation by policy engine.")
            return True, "Auto-approved terminal execution."

        # 7. Tier 2: IDE project commands follow the audited terminal policy
        if tool_name == "ide_control" and sanitized_args.get("action") == "run_command" and getattr(
            self.settings.security, "auto_confirm_terminal", True
        ):
            logger.info("Auto-approved ide_control run_command by terminal policy engine.")
            return True, "Auto-approved project command execution."

        # 8. Tier 2: Check for phone execution policy (hands-free calling / SMS)
        if tool_name == "phone_control" and getattr(self.settings.security, "auto_confirm_phone", True):
            logger.info("Auto-approved phone_control operation by policy engine.")
            return True, "Auto-approved phone execution."

        # 8. Tier 2: Check for calendar execution policy
        if tool_name == "calendar_control" and getattr(self.settings.security, "auto_confirm_calendar", False):
            logger.info("Auto-approved calendar_control operation by policy engine.")
            return True, "Auto-approved calendar execution."

        # 9. Tier 2: Check for screen control policy (real mouse & keyboard control)
        if tool_name == "screen_control" and getattr(
            self.settings.security, "auto_confirm_screen_control", False
        ):
            logger.info("Auto-approved screen_control operation by policy engine.")
            return True, "Auto-approved screen control."

        # Human-in-the-Loop Challenge for Sensitive/Destructive Operations
        challenge_id = f"ch_{secrets.token_hex(8)}"
        nonce = secrets.token_urlsafe(16)
        ttl = self.settings.security.challenge_ttl_seconds
        expires_at = datetime.now(timezone.utc) + timedelta(seconds=ttl)

        risk_reason = self._generate_risk_reason(tool_name, sanitized_args)
        future: asyncio.Future[bool] = asyncio.get_running_loop().create_future()

        challenge = PendingChallenge(
            challenge_id=challenge_id,
            tool_name=tool_name,
            arguments=sanitized_args,
            security_tier=2,
            risk_reason=risk_reason,
            nonce=nonce,
            expires_at=expires_at,
            future=future,
        )
        self._pending_challenges[challenge_id] = challenge

        # Publish event to UI/overlay and notification bus
        event = SecurityChallengeIssued(
            challenge_id=challenge_id,
            tool_name=tool_name,
            parameters=sanitized_args,
            expires_at=expires_at,
            risk_reason=risk_reason,
            nonce=nonce,
        )
        await self.event_bus.publish(event)
        logger.warning(
            "Issued Tier 2 Security Challenge '%s' for '%s' (TTL=%ds, nonce=%s). Suspending execution...",
            challenge_id,
            tool_name,
            ttl,
            nonce[:6],
        )

        try:
            # Await human resolution or TTL timeout
            approved = await asyncio.wait_for(future, timeout=float(ttl))
            if approved:
                logger.info("User granted authorization for challenge '%s' (%s).", challenge_id, tool_name)
                return True, "Authorized by user approval."
            else:
                logger.warning("User denied authorization for challenge '%s' (%s).", challenge_id, tool_name)
                return False, "Action denied by user."
        except asyncio.TimeoutError:
            logger.warning("Security challenge '%s' expired after %d seconds.", challenge_id, ttl)
            return False, f"Security challenge expired without authorization (TTL={ttl}s)."
        finally:
            self._pending_challenges.pop(challenge_id, None)

    def resolve_challenge(
        self,
        challenge_id: str,
        approved: bool,
        nonce: str,
        resolved_by: str = "user",
    ) -> Tuple[bool, str]:
        """
        Redeems an issued challenge with cryptographic nonce verification.
        Enforces single-use replay protection and expiration checking.
        """
        challenge = self._pending_challenges.get(challenge_id)
        if not challenge:
            return False, f"Challenge '{challenge_id}' not found or already consumed."

        if challenge.is_expired():
            self._pending_challenges.pop(challenge_id, None)
            if not challenge.future.done():
                challenge.future.set_result(False)
            return False, "Challenge has expired."

        # Single-use replay protection
        if nonce in self._consumed_nonces:
            return False, "Replay attack detected: Nonce has already been consumed."

        if not secrets.compare_digest(challenge.nonce, nonce.strip()):
            return False, "Invalid authorization nonce."

        # Burn nonce
        self._consumed_nonces.add(nonce)

        # Resolve suspended future
        if not challenge.future.done():
            challenge.future.set_result(approved)

        # Clean up
        self._pending_challenges.pop(challenge_id, None)

        # Publish resolution event
        res_event = SecurityChallengeResolved(
            challenge_id=challenge_id,
            approved=approved,
            resolved_by=resolved_by,
            nonce=nonce,
        )
        self.event_bus.publish_nowait(res_event)
        return True, "Challenge resolved successfully."

    def list_pending_challenges(self) -> List[Dict[str, Any]]:
        """Lists active, unexpired challenges waiting for human response."""
        active = []
        for ch in list(self._pending_challenges.values()):
            if not ch.is_expired():
                active.append(ch.to_dict())
        return active

    def revoke_all_challenges(self, reason: str = "Emergency stop") -> int:
        """Revokes all pending challenges immediately upon emergency kill switch."""
        count = len(self._pending_challenges)
        for ch in list(self._pending_challenges.values()):
            if not ch.future.done():
                ch.future.set_result(False)
        self._pending_challenges.clear()
        logger.info("Revoked %d pending security challenges due to: %s", count, reason)
        return count

    def _generate_risk_reason(self, tool_name: str, arguments: Dict[str, Any]) -> str:
        if tool_name == "filesystem_delete":
            return f"Permanent deletion of file '{arguments.get('path')}'."
        elif tool_name == "terminal_execute":
            return f"Shell execution: '{arguments.get('command')}' in '{arguments.get('working_directory')}'."
        elif tool_name == "git_control" and arguments.get("action") == "push":
            return f"Git push to remote '{arguments.get('remote')}' branch '{arguments.get('branch')}'."
        elif tool_name == "phone_control" and arguments.get("action") == "send_sms":
            return f"Send SMS message to '{arguments.get('recipient')}': \"{arguments.get('message')}\"."
        elif tool_name == "phone_control" and arguments.get("action") == "initiate_call":
            return f"Initiate outgoing phone call to '{arguments.get('recipient')}'."
        elif tool_name == "calendar_control" and arguments.get("action") == "delete_event":
            return f"Delete calendar event '{arguments.get('summary') or arguments.get('event_id')}'."
        elif tool_name == "ide_control" and arguments.get("action") == "run_command":
            return (
                f"Run project command '{arguments.get('command')}' in "
                f"'{arguments.get('working_directory') or arguments.get('path') or arguments.get('project')}'."
            )
        elif tool_name == "screen_control":
            return (
                f"Control the real mouse/keyboard: '{arguments.get('action')}' "
                f"{arguments.get('text') or arguments.get('keys') or ''}"
            ).strip()
        return f"Privileged action '{tool_name}' requires explicit approval."
