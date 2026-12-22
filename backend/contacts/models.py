"""
contacts/models.py -- Contact data model and E.164 phone formatting for Bujji.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any, List, Optional


E164_REGEX = re.compile(r"^\+[1-9]\d{6,14}$")


def validate_e164_phone(phone: str, default_country_code: str = "+91") -> str:
    """
    Validates and normalizes phone number to strict E.164 format (+[country_code][subscriber_number]).
    Example: '9876543210' -> '+919876543210', '+91 98765-43210' -> '+919876543210'.
    Raises ValueError on invalid format.
    """
    if not phone or not isinstance(phone, str) or not phone.strip():
        raise ValueError("Phone number must be a non-empty string")

    # Strip whitespace, dashes, dots, brackets
    cleaned = re.sub(r"[\s\-\(\)\.]", "", phone.strip())

    if cleaned.startswith("00"):
        cleaned = "+" + cleaned[2:]
    elif not cleaned.startswith("+"):
        # Default 10-digit Indian mobile number
        if len(cleaned) == 10 and cleaned.isdigit():
            cleaned = default_country_code + cleaned
        elif len(cleaned) == 11 and cleaned.startswith("0") and cleaned.isdigit():
            cleaned = default_country_code + cleaned[1:]
        else:
            masked = cleaned[:3] + "******" + cleaned[-2:] if len(cleaned) >= 5 else "******"
            raise ValueError(f"Phone number '{masked}' is not valid E.164 format (+[1-9][digits]{{6,14}})")

    if not E164_REGEX.match(cleaned):
        # Mask digits for safe exception reporting
        masked = cleaned[:3] + "******" + cleaned[-2:] if len(cleaned) >= 5 else "******"
        raise ValueError(f"Phone number '{masked}' is not valid E.164 format (+[1-9][digits]{{6,14}})")

    return cleaned


def mask_phone_number(phone: str) -> str:
    """Masks phone number preserving country code and last 2 digits (+91 ******10)."""
    if not phone:
        return ""
    digits = re.sub(r"\D", "", phone)
    if len(digits) >= 2:
        return f"+91 ******{digits[-2:]}"
    return "******"


@dataclass
class Contact:
    canonical_name: str
    phone: str
    aliases: List[str] = field(default_factory=list)
    relationship: Optional[str] = None
    whatsapp_available: bool = True
    email: Optional[str] = None
    notes: Optional[str] = None
    first_seen_at: float = field(default_factory=time.time)
    verified_at: Optional[float] = None
    send_count: int = 0

    def __post_init__(self) -> None:
        if self.phone:
            try:
                self.phone = validate_e164_phone(self.phone)
            except ValueError:
                # Keep raw if already stored but normalize when valid
                pass

    def matches(self, query: str) -> bool:
        """Check if query matches canonical name, aliases, or relationship."""
        q = query.strip().lower()
        if not q:
            return False
        if self.canonical_name.lower() == q:
            return True
        if self.relationship and self.relationship.lower() == q:
            return True
        for alias in self.aliases:
            if alias.lower() == q:
                return True
        return False

    def is_first_time_recipient(self, channel: str = "whatsapp", resolver: Optional[Any] = None) -> bool:
        """Return True if recipient has never had a verified send in confirmed_recipients ledger."""
        if resolver is not None:
            return resolver.is_first_time_recipient(self.canonical_name, channel=channel)
        try:
            from contacts.contact_resolver import contact_resolver
            return contact_resolver.is_first_time_recipient(self.canonical_name, channel=channel)
        except Exception:
            return self.verified_at is None

    def masked_phone(self) -> str:
        """Return privacy-masked phone number."""
        return mask_phone_number(self.phone)

    def last_two_digits(self) -> str:
        """Return last 2 digits of phone number for spoken disambiguation."""
        digits = re.sub(r"\D", "", self.phone)
        return digits[-2:] if len(digits) >= 2 else "00"

    def mark_sent(self) -> None:
        """Disabled: confirmed recipient state is managed strictly via record_verified_send."""
        raise RuntimeError("Direct modification of recipient state is disabled; use record_verified_send(contact_id, channel)")

    def to_dict(self) -> dict:
        return {
            "canonical_name": self.canonical_name,
            "phone": self.phone,
            "aliases": self.aliases,
            "relationship": self.relationship,
            "whatsapp_available": self.whatsapp_available,
            "email": self.email,
            "notes": self.notes,
            "first_seen_at": self.first_seen_at,
            "verified_at": self.verified_at,
            "send_count": self.send_count,
        }

    @classmethod
    def from_dict(cls, data: dict) -> Contact:
        return cls(
            canonical_name=data["canonical_name"],
            phone=data.get("phone", ""),
            aliases=data.get("aliases", []),
            relationship=data.get("relationship"),
            whatsapp_available=data.get("whatsapp_available", True),
            email=data.get("email"),
            notes=data.get("notes"),
            first_seen_at=data.get("first_seen_at", time.time()),
            verified_at=data.get("verified_at"),
            send_count=data.get("send_count", 0),
        )
