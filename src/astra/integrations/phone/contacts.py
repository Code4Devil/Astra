"""
Contacts Resolver and VCard Parser for Astra 2.0.

Resolves human contact names ("Mom", "Rahul", "Dr. Smith") to telephone numbers
and looks up incoming caller identities from KDE Connect VCards and local contact cache.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
import re
from typing import Any, Dict, List, Optional

from astra.config.xdg import get_data_dir

logger = logging.getLogger("astra.integrations.phone.contacts")


def normalize_number(phone: str) -> str:
    """Strips dashes, spaces, brackets, and leading punctuation from phone numbers."""
    if not phone:
        return ""
    # Keep leading + if present, strip all other non-digits
    has_plus = phone.strip().startswith("+")
    digits = re.sub(r"[^\d]", "", phone)
    return f"+{digits}" if has_plus else digits


class ContactsManager:
    """
    Manages contact book resolution for phone calls and SMS messages.
    Supports KDE Connect VCard synchronization and persistent user-defined contacts.
    """

    def __init__(
        self,
        data_dir: Optional[Path] = None,
        vcard_dir: Optional[Path] = None,
    ) -> None:
        self.data_dir = data_dir or get_data_dir()
        self.contacts_file = self.data_dir / "phone_contacts.json"
        # VCard directory is injectable so tests and alternate data dirs never
        # silently read the real user's synchronized phone book.
        self.vcard_dir = vcard_dir or (Path.home() / ".local" / "share" / "kpeoplevcard")
        self._contacts_cache: Dict[str, Dict[str, Any]] = {}
        self._load_local_contacts()
        self._load_kdeconnect_vcards()

    def _load_local_contacts(self) -> None:
        """Loads locally remembered contacts from Astra data directory."""
        if self.contacts_file.exists():
            try:
                data = json.loads(self.contacts_file.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    self._contacts_cache.update(data)
            except Exception as e:
                logger.warning("Could not read local phone contacts: %s", e)

    def _save_local_contacts(self) -> None:
        """Saves contact cache to disk."""
        try:
            self.contacts_file.parent.mkdir(parents=True, exist_ok=True)
            self.contacts_file.write_text(
                json.dumps(self._contacts_cache, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
        except Exception as e:
            logger.error("Failed to save phone contacts: %s", e)

    def _load_kdeconnect_vcards(self) -> None:
        """Parses VCards synchronized by KDE Connect to ~/.local/share/kpeoplevcard."""
        vcard_dir = self.vcard_dir
        if not vcard_dir.exists():
            return

        try:
            for vcard_file in vcard_dir.rglob("*.vcf"):
                self._parse_vcard_file(vcard_file)
        except Exception as e:
            logger.debug("Failed reading KDE Connect VCards: %s", e)

    def _parse_vcard_file(self, filepath: Path) -> None:
        """Extracts FN (Full Name) and TEL from a VCF file."""
        try:
            content = filepath.read_text(encoding="utf-8", errors="ignore")
            name = None
            numbers = []

            for line in content.splitlines():
                line = line.strip()
                if line.startswith("FN:") or line.startswith("fn:"):
                    name = line[3:].strip()
                elif re.match(r"^TEL[;:]", line, re.IGNORECASE):
                    parts = line.split(":", 1)
                    if len(parts) == 2:
                        num = parts[1].strip()
                        if num:
                            numbers.append(num)

            if name and numbers:
                clean_name = name.lower()
                if clean_name not in self._contacts_cache:
                    self._contacts_cache[clean_name] = {
                        "name": name,
                        "phone": numbers[0],
                        "all_numbers": list(dict.fromkeys(numbers)),
                        "source": "kdeconnect_vcard",
                    }
                else:
                    existing = self._contacts_cache[clean_name]
                    current_nums = existing.get("all_numbers", [])
                    for num in numbers:
                        if num not in current_nums:
                            current_nums.append(num)
                    existing["all_numbers"] = current_nums
                    if not existing.get("phone") and numbers:
                        existing["phone"] = numbers[0]
        except Exception as e:
            logger.debug("Error parsing VCard %s: %s", filepath, e)

    def add_contact(self, name: str, phone: str) -> Dict[str, Any]:
        """Manually adds or updates a contact in the local Astra contact book."""
        clean_key = name.strip().lower()
        norm_phone = normalize_number(phone)

        # Preserve numbers synced from KDE Connect when the user adds a contact
        # manually, and never lose previously saved manual numbers.
        all_numbers: List[str] = [norm_phone]
        existing = self._contacts_cache.get(clean_key)
        if existing:
            for num in list(existing.get("all_numbers") or []) + [existing.get("phone", "")]:
                normalized = normalize_number(num) if num else ""
                if normalized and normalized not in all_numbers:
                    all_numbers.append(normalized)

        entry = {
            "name": name.strip(),
            "phone": norm_phone,
            "all_numbers": all_numbers,
            "source": "manual",
        }
        self._contacts_cache[clean_key] = entry
        self._save_local_contacts()
        logger.info("Saved contact '%s': %s", name, norm_phone)
        return entry

    @staticmethod
    def _name_match_quality(query: str, key: str, name: str) -> int:
        """Scores how well a lowercased query matches a contact key/display name."""
        q = query.strip().lower()
        if not q:
            return 0
        key_l = key.strip().lower()
        name_l = (name or key).strip().lower()

        if q == key_l or q == name_l:
            return 40
        if key_l.startswith(q) or name_l.startswith(q):
            return 30
        if any(word == q for word in re.split(r"[\s\-_.]+", name_l) if word):
            return 25
        if q in name_l or q in key_l:
            return 20
        return 0

    def find_contact(self, query: str) -> Optional[Dict[str, Any]]:
        """
        Looks up a contact by name or phone number.

        Matches are ranked instead of returning the first dictionary hit: exact
        matches beat prefix and substring matches, and user-curated (manual)
        contacts outrank entries synced from KDE Connect, so a saved "Mom" is
        never shadowed by a similarly named synced contact.
        """
        q = query.strip().lower()
        if not q:
            return None

        norm_q = normalize_number(query)
        has_number = bool(norm_q) and len(re.sub(r"\D", "", norm_q)) >= 7

        best_entry: Optional[Dict[str, Any]] = None
        best_score = 0

        for key, entry in self._contacts_cache.items():
            score = 0

            if has_number:
                numbers = entry.get("all_numbers") or [entry.get("phone", "")]
                if any(normalize_number(num) == norm_q for num in numbers if num):
                    score = 100

            if score == 0:
                score = self._name_match_quality(q, key, str(entry.get("name", "")))
            if score == 0:
                continue

            if entry.get("source") == "manual":
                score += 20

            if score > best_score:
                best_score = score
                best_entry = entry

        if best_entry:
            return best_entry

        # Fuzzy similarity match (handles typos or voice transcription variance)
        from difflib import get_close_matches
        fuzzy_matches = get_close_matches(q, self._contacts_cache.keys(), n=1, cutoff=0.7)
        if fuzzy_matches:
            return self._contacts_cache[fuzzy_matches[0]]

        return None

    def resolve_phone_number(self, target: str) -> Optional[str]:
        """
        Resolves a target (which could be a name like 'Mom' or an actual phone number)
        to a normalized phone number string.
        """
        # If already formatted as digits or +digits
        cleaned = target.strip()
        digits_only = re.sub(r"[^\d]", "", cleaned)
        if len(digits_only) >= 7 and (cleaned.startswith("+") or cleaned[0].isdigit()):
            return normalize_number(cleaned)

        # Otherwise resolve via contact lookup
        contact = self.find_contact(target)
        if contact:
            return contact.get("phone")
        return None

    def resolve_caller_name(self, phone_number: str) -> str:
        """
        Returns the contact name for a phone number if known, otherwise returns the number.
        """
        contact = self.find_contact(phone_number)
        if contact and contact.get("name"):
            return contact["name"]
        return phone_number

    def list_all(self, limit: int = 50) -> List[Dict[str, Any]]:
        """Returns all known contacts."""
        return list(self._contacts_cache.values())[:limit]
