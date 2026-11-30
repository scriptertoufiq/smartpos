"""Formatting and validation helpers (no database)."""

from __future__ import annotations

from decimal import Decimal

import pytest

from smartpos.core.exceptions import ValidationError
from smartpos.utils import formatting, validators


@pytest.mark.parametrize("value, text", [
    (Decimal("60.000"), "60"), (Decimal("2.500"), "2.5"), (Decimal("0.125"), "0.125"),
    (Decimal("1234.000"), "1,234"), (Decimal("0"), "0"), (Decimal("-3.000"), "-3"),
])
def test_quantities_drop_trailing_zeros(value, text):
    assert formatting.quantity(value) == text


def test_money_has_two_places_and_an_optional_symbol():
    assert formatting.money(Decimal("1250")) == "1,250.00"
    assert formatting.money(Decimal("1250"), "BDT") == "BDT 1,250.00"


@pytest.mark.parametrize("phone, ok", [
    ("01711000000", True), ("+880 1711-000000", True), ("(02) 955 1234", True),
    ("abc", False), ("12345", False), ("1" * 16, False), ("017+1100000", False),
])
def test_phone_numbers(phone, ok):
    assert validators.valid_phone(phone) is ok


@pytest.mark.parametrize("email, ok", [
    ("a@b.co", True), ("first.last@shop.com.bd", True),
    ("not-an-email", False), ("a@b", False), ("a b@c.com", False),
])
def test_email_addresses(email, ok):
    assert validators.valid_email(email) is ok


def test_blank_contact_details_are_allowed():
    assert validators.clean_phone("  ") is None
    assert validators.clean_email("") is None


def test_require_helpers():
    assert validators.require_non_empty("  x ", "Name") == "x"
    with pytest.raises(ValidationError):
        validators.require_non_empty(" ", "Name")
    with pytest.raises(ValidationError):
        validators.require_positive(Decimal("0"), "Amount")
