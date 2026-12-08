"""
Privacy Guard and Redaction Engine for Astra 2.0.

Provides strict local desktop privacy protection:
- Intercepts sensitive window classes (password managers, keyrings, auth prompts).
- Intercepts private browsing titles (Incognito, InPrivate, Tor).
- Redacts high-entropy credentials, tokens, and private keys from OCR output before ingestion.
"""

from __future__ import annotations

import logging
import re
from typing import Optional, Set

logger = logging.getLogger(__name__)


# Default blacklisted desktop window classes (case-insensitive)
DEFAULT_BLACKLIST_CLASSES: Set[str] = {
    "1password",
    "1password-cli",
    "bitwarden",
    "keepassxc",
    "keepass",
    "org.keepassxc.keepassxc",
    "seahorse",
    "org.gnome.seahorse",
    "gnome-keyring",
    "gcr-prompter",
    "polkit-gnome-authentication-agent-1",
    "kwallet",
    "kwalletd5",
    "nngceckbapebfimnlniiiahkandclblb",  # Bitwarden extension window
}

# Default blacklisted title patterns (case-insensitive regex)
DEFAULT_BLACKLIST_TITLE_PATTERNS = [
    re.compile(r"\bincognito\b", re.IGNORECASE),
    re.compile(r"\bprivate\s+browsing\b", re.IGNORECASE),
    re.compile(r"\binprivate\b", re.IGNORECASE),
    re.compile(r"\btor\s+browser\b", re.IGNORECASE),
    re.compile(r"\bvault\b", re.IGNORECASE),
    re.compile(r"\bpassword\s+manager\b", re.IGNORECASE),
    re.compile(r"\bauthentication\s+required\b", re.IGNORECASE),
]

# Sensitive patterns for OCR text redaction
REDACTION_PATTERNS = [
    # JWT tokens
    (re.compile(r"eyJ[A-Za-z0-9_-]+\.eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+"), "[JWT_REDACTED]"),
    # OpenAI API keys
    (re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b"), "[OPENAI_KEY_REDACTED]"),
    # GitHub personal access tokens
    (re.compile(r"\bghp_[A-Za-z0-9]{36}\b"), "[GITHUB_TOKEN_REDACTED]"),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{82}\b"), "[GITHUB_PAT_REDACTED]"),
    # Slack tokens
    (re.compile(r"\bxox[baprs]-[0-9]{10,13}-[0-9]{10,13}-[a-zA-Z0-9]{24,32}\b"), "[SLACK_TOKEN_REDACTED]"),
    # Generic Bearer tokens
    (re.compile(r"(?i)\bbearer\s+[A-Za-z0-9\-_=.]+\b"), "Bearer [TOKEN_REDACTED]"),
    # Key-value secret assignments
    (
        re.compile(r'(?i)\b(password|passwd|secret|api_key|access_key|auth_token)\s*[:=]\s*["\']?([^"\'\s,]+)["\']?'),
        r"\1: [REDACTED]",
    ),
    # Credit card numbers
    (re.compile(r"\b(?:\d{4}[ -]?){3}\d{4}\b"), "[CARD_REDACTED]"),
    # Private Key blocks
    (
        re.compile(r"-----BEGIN (?:RSA )?PRIVATE KEY-----[\s\S]+?-----END (?:RSA )?PRIVATE KEY-----"),
        "[PRIVATE_KEY_REDACTED]",
    ),
]


class PrivacyGuard:
    """
    Enforces privacy policies on screen capture, OCR, and Hyprland perception.
    Guarantees blacklisted windows are never ingested or transmitted.
    """

    def __init__(
        self,
        blacklist_classes: Optional[Set[str]] = None,
        custom_title_patterns: Optional[list[re.Pattern]] = None,
    ) -> None:
        self.blacklist_classes = {
            c.lower() for c in (blacklist_classes if blacklist_classes is not None else DEFAULT_BLACKLIST_CLASSES)
        }
        self.title_patterns = (
            custom_title_patterns if custom_title_patterns is not None else list(DEFAULT_BLACKLIST_TITLE_PATTERNS)
        )
        self._privacy_shield_active = False

    def is_blacklisted(self, window_class: Optional[str] = None, window_title: Optional[str] = None) -> bool:
        """
        Determines whether the given window is classified as private or sensitive.
        Matches window class against known secrets managers, and title against private browsing patterns.
        """
        if self._privacy_shield_active:
            return True

        if window_class and window_class.strip().lower() in self.blacklist_classes:
            return True

        if window_title:
            for pattern in self.title_patterns:
                if pattern.search(window_title):
                    return True

        return False

    def redact_sensitive_text(self, text: str) -> str:
        """
        Redacts credentials, private keys, and high-entropy secrets from text.
        """
        if not text:
            return ""

        redacted = text
        for pattern, replacement in REDACTION_PATTERNS:
            redacted = pattern.sub(replacement, redacted)

        return redacted

    def filter_screen_context(
        self,
        window_class: Optional[str],
        window_title: Optional[str],
        extracted_text: str,
    ) -> str:
        """
        High-level filter for OCR output:
        Returns a protected notice if the window is blacklisted,
        or the scrubbed text with credentials redacted.
        """
        if self.is_blacklisted(window_class, window_title):
            logger.info("Screen capture suppressed for blacklisted window '%s'", window_class)
            return "[PROTECTED: SENSITIVE WINDOW ACTIVE]"

        return self.redact_sensitive_text(extracted_text)
