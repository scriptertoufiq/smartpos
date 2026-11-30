"""Input checks shared by the UI forms and the services."""

from __future__ import annotations

import re
from decimal import Decimal

from smartpos.core.exceptions import ValidationError

# Digits with the separators people actually type: +880 1711-000000, (02) 955 1234.
_PHONE_CHARS = re.compile(r"^\+?[0-9 ()\-.]+$")
MIN_PHONE_DIGITS = 6
MAX_PHONE_DIGITS = 15          # the E.164 limit

# Deliberately loose: one @, something on each side, a dot in the domain, no
# spaces. Anything stricter rejects real addresses.
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def require_non_empty(value: str, field: str) -> str:
    """Raise ValidationError if the string is blank; return it stripped."""
    cleaned = (value or "").strip()
    if not cleaned:
        raise ValidationError(f"{field} is required.")
    return cleaned


def require_positive(value: Decimal, field: str) -> Decimal:
    amount = Decimal(str(value))
    if amount <= 0:
        raise ValidationError(f"{field} must be greater than zero.")
    return amount


def valid_phone(value: str) -> bool:
    text = (value or "").strip()
    if not text or not _PHONE_CHARS.match(text) or "+" in text[1:]:
        return False
    digits = sum(ch.isdigit() for ch in text)
    return MIN_PHONE_DIGITS <= digits <= MAX_PHONE_DIGITS


def valid_email(value: str) -> bool:
    return bool(_EMAIL.match((value or "").strip()))


def clean_phone(value: str | None) -> str | None:
    """A phone number as stored, or None when blank. Raises if malformed."""
    text = (value or "").strip()
    if not text:
        return None
    if not valid_phone(text):
        raise ValidationError(
            f"{text!r} is not a phone number. Use digits, optionally with + at "
            f"the start and spaces or dashes ({MIN_PHONE_DIGITS}–{MAX_PHONE_DIGITS} "
            "digits).")
    return text


def clean_email(value: str | None) -> str | None:
    """An email address as stored, or None when blank. Raises if malformed."""
    text = (value or "").strip()
    if not text:
        return None
    if not valid_email(text):
        raise ValidationError(f"{text!r} is not an email address.")
    return text
