"""
Unit and penetration tests for Astra 2.0 Security Gateway.

Tests:
- Path traversal rejection (/etc, ~/.ssh, ../../)
- Tier 0, Tier 1, and Tier 2 access enforcement
- Challenge-response protocol with single-use nonces
- Replay attack mitigation
- TTL expiration
"""

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest

from astra.config.settings import AstraSettings
from astra.events.bus import AsyncEventBus
from astra.events.events import SecurityChallengeIssued
from astra.security.gateway import SecurityGateway, validate_safe_path


class TestSecurityGateway(unittest.IsolatedAsyncioTestCase):

    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.workspace = Path(self.tmp.name) / "workspace"
        self.workspace.mkdir(parents=True, exist_ok=True)

        self.settings = AstraSettings()
        self.settings.security.workspace_root = str(self.workspace)
        self.settings.security.allowed_directories = [str(self.workspace)]
        self.settings.security.challenge_ttl_seconds = 2  # Short TTL for test

        self.bus = AsyncEventBus(max_queue_size=50)
        await self.bus.start()
        self.gateway = SecurityGateway(event_bus=self.bus, settings=self.settings)

    async def asyncTearDown(self):
        await self.bus.stop(timeout=1.0)
        self.tmp.cleanup()

    def test_path_traversal_and_jail_prevention(self):
        allowed_roots = [self.workspace]

        # 1. Direct forbidden roots
        self.assertFalse(validate_safe_path("/etc/passwd", allowed_roots)[0])
        self.assertFalse(validate_safe_path("/root/.bashrc", allowed_roots)[0])
        self.assertFalse(validate_safe_path("/usr/bin/bash", allowed_roots)[0])
        self.assertFalse(validate_safe_path("~/.ssh/id_rsa", allowed_roots)[0])

        # 2. Directory traversal attacks (../../)
        traversal_attack = str(self.workspace / ".." / ".." / "etc" / "shadow")
        self.assertFalse(validate_safe_path(traversal_attack, allowed_roots)[0])

        # 3. Path outside allowed workspace
        outside_path = Path(self.tmp.name) / "outside.txt"
        self.assertFalse(validate_safe_path(outside_path, allowed_roots)[0])

        # 4. Valid path within workspace
        valid_path = self.workspace / "src" / "main.py"
        self.assertTrue(validate_safe_path(valid_path, allowed_roots)[0])

    async def test_tier_0_auto_approved(self):
        # linux_media_control is Tier 0
        approved, reason = await self.gateway.evaluate_and_authorize(
            tool_name="linux_media_control",
            arguments={"subsystem": "volume", "action": "set", "value": "50%"},
        )
        self.assertTrue(approved)
        self.assertIn("Auto-approved", reason)

    async def test_tier_1_scoped_workspace_approved(self):
        target_file = self.workspace / "notes.txt"
        approved, reason = await self.gateway.evaluate_and_authorize(
            tool_name="filesystem_write",
            arguments={"path": str(target_file), "content": "Hello Astra", "mode": "overwrite"},
        )
        self.assertTrue(approved)
        self.assertIn("Auto-approved", reason)

    async def test_tier_2_challenge_approval_with_nonce(self):
        """Tier 2 operation (filesystem_delete) requires out-of-band user approval with single-use nonce."""
        target_file = self.workspace / "delete_me.txt"
        issued_challenges = []

        def _on_challenge_issued(ev: SecurityChallengeIssued):
            issued_challenges.append(ev)

        self.bus.subscribe(SecurityChallengeIssued, _on_challenge_issued)

        # Trigger authorization in background task
        auth_task = asyncio.create_task(
            self.gateway.evaluate_and_authorize(
                tool_name="filesystem_delete",
                arguments={"path": str(target_file), "backup_first": True},
            )
        )

        # Wait for challenge to be issued on the bus
        for _ in range(50):
            if issued_challenges:
                break
            await asyncio.sleep(0.02)

        self.assertEqual(len(issued_challenges), 1)
        ch_event = issued_challenges[0]

        # Redeem challenge with correct nonce and approved=True
        success, msg = self.gateway.resolve_challenge(
            challenge_id=ch_event.challenge_id,
            approved=True,
            nonce=ch_event.nonce,
        )
        self.assertTrue(success)

        approved, reason = await auth_task
        self.assertTrue(approved)
        self.assertIn("Authorized by user approval", reason)

        # 4. Verify Replay Protection: Trying to reuse the same challenge/nonce must fail!
        replay_success, replay_msg = self.gateway.resolve_challenge(
            challenge_id=ch_event.challenge_id,
            approved=True,
            nonce=ch_event.nonce,
        )
        self.assertFalse(replay_success)

    async def test_tier_2_challenge_denial(self):
        """User rejects the challenge."""
        target_file = self.workspace / "deny_me.txt"
        issued_challenges = []
        self.bus.subscribe(SecurityChallengeIssued, lambda ev: issued_challenges.append(ev))

        auth_task = asyncio.create_task(
            self.gateway.evaluate_and_authorize(
                tool_name="filesystem_delete",
                arguments={"path": str(target_file), "backup_first": False},
            )
        )

        for _ in range(50):
            if issued_challenges:
                break
            await asyncio.sleep(0.02)

        ch = issued_challenges[0]
        self.gateway.resolve_challenge(challenge_id=ch.challenge_id, approved=False, nonce=ch.nonce)

        approved, reason = await auth_task
        self.assertFalse(approved)
        self.assertIn("denied", reason.lower())

    async def test_tier_2_ttl_expiration(self):
        """Challenge expires automatically after challenge_ttl_seconds."""
        target_file = self.workspace / "expire_me.txt"
        # TTL is 2s from asyncSetUp
        approved, reason = await self.gateway.evaluate_and_authorize(
            tool_name="filesystem_delete",
            arguments={"path": str(target_file), "backup_first": False},
        )
        self.assertFalse(approved)
        self.assertIn("expired", reason.lower())

    async def test_invalid_tool_schema_rejected(self):
        """Malformed or hallucinated arguments must be rejected before reaching actuators."""
        approved, reason = await self.gateway.evaluate_and_authorize(
            tool_name="filesystem_read",
            arguments={"invalid_param": 12345},  # Missing required 'path'
        )
        self.assertFalse(approved)
        self.assertIn("Invalid tool arguments", reason)
