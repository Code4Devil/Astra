"""
Automated Unit Tests for PrivacyGuard and Secret Redaction Engine.
"""

import unittest

from astra.perception.privacy import PrivacyGuard


class TestPrivacyGuard(unittest.TestCase):
    """Verifies blacklist enforcement and regex credential redaction."""

    def setUp(self):
        self.guard = PrivacyGuard()

    def test_blacklisted_window_classes(self):
        """Ensures password managers and keyrings are flagged as sensitive."""
        self.assertTrue(self.guard.is_blacklisted(window_class="Bitwarden"))
        self.assertTrue(self.guard.is_blacklisted(window_class="bitwarden"))
        self.assertTrue(self.guard.is_blacklisted(window_class="1Password"))
        self.assertTrue(self.guard.is_blacklisted(window_class="keepassxc"))
        self.assertTrue(self.guard.is_blacklisted(window_class="org.keepassxc.KeePassXC"))
        self.assertTrue(self.guard.is_blacklisted(window_class="seahorse"))
        self.assertTrue(self.guard.is_blacklisted(window_class="gnome-keyring"))

        # Non-sensitive apps should not be blacklisted
        self.assertFalse(self.guard.is_blacklisted(window_class="code"))
        self.assertFalse(self.guard.is_blacklisted(window_class="firefox"))
        self.assertFalse(self.guard.is_blacklisted(window_class="kitty"))

    def test_blacklisted_window_titles(self):
        """Ensures private browsing windows and vaults are flagged by title."""
        self.assertTrue(self.guard.is_blacklisted(window_title="Google Chrome - Incognito"))
        self.assertTrue(self.guard.is_blacklisted(window_title="Mozilla Firefox (Private Browsing)"))
        self.assertTrue(self.guard.is_blacklisted(window_title="Tor Browser - Default Identity"))
        self.assertTrue(self.guard.is_blacklisted(window_title="Personal Vault - Keepass"))

        # Standard browsing should be allowed
        self.assertFalse(self.guard.is_blacklisted(window_title="GitHub - Project Dashboard"))
        self.assertFalse(self.guard.is_blacklisted(window_title="FastAPI Documentation"))

    def test_privacy_shield_override(self):
        """Verifies that activating the privacy shield blocks all windows."""
        self.assertFalse(self.guard.is_blacklisted(window_class="code", window_title="main.py"))
        self.guard._privacy_shield_active = True
        self.assertTrue(self.guard.is_blacklisted(window_class="code", window_title="main.py"))

    def test_credential_redaction(self):
        """Ensures API keys, JWTs, and private keys are scrubbed from text."""
        raw_text = (
            "Configuration setup:\n"
            "OPENAI_KEY=sk-abc1234567890abcdef1234567890\n"
            "GH_TOKEN=ghp_1234567890abcdefghijklmnopqrstuvwxyz\n"
            "Authorization: Bearer my-secret-session-token-123\n"
            "AUTH_JWT=eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.do_not_leak_this\n"
            "password: supersecretpassword123\n"
            "Credit card on file: 4111 2222 3333 4444\n"
        )
        scrubbed = self.guard.redact_sensitive_text(raw_text)

        self.assertNotIn("sk-abc1234567890abcdef1234567890", scrubbed)
        self.assertIn("[OPENAI_KEY_REDACTED]", scrubbed)

        self.assertNotIn("ghp_1234567890abcdefghijklmnopqrstuvwxyz", scrubbed)
        self.assertIn("[GITHUB_TOKEN_REDACTED]", scrubbed)

        self.assertNotIn("my-secret-session-token-123", scrubbed)
        self.assertIn("Bearer [TOKEN_REDACTED]", scrubbed)

        self.assertNotIn("do_not_leak_this", scrubbed)
        self.assertIn("[JWT_REDACTED]", scrubbed)

        self.assertNotIn("supersecretpassword123", scrubbed)
        self.assertIn("password: [REDACTED]", scrubbed)

        self.assertNotIn("4111 2222 3333 4444", scrubbed)
        self.assertIn("[CARD_REDACTED]", scrubbed)

    def test_filter_screen_context(self):
        """Verifies filter_screen_context returns protection notices for sensitive windows."""
        protected = self.guard.filter_screen_context(
            window_class="Bitwarden",
            window_title="My Vault",
            extracted_text="Master password entry",
        )
        self.assertEqual(protected, "[PROTECTED: SENSITIVE WINDOW ACTIVE]")

        allowed = self.guard.filter_screen_context(
            window_class="code",
            window_title="app.py",
            extracted_text="def main(): return True",
        )
        self.assertEqual(allowed, "def main(): return True")


if __name__ == "__main__":
    unittest.main()
