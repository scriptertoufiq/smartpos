"""Display formatting for money, quantities and dates."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal


def money(amount: Decimal, symbol: str | None = None) -> str:
    """Format an amount for display, e.g. 'BDT 1,250.00'."""
    text = f"{Decimal(str(amount or 0)):,.2f}"
    return f"{symbol} {text}" if symbol else text


def quantity(value: Decimal) -> str:
    """Format a quantity, trimming trailing zeros ('2.500' -> '2.5', '60.000' -> '60')."""
    number = Decimal(str(value if value is not None else 0)).quantize(Decimal("0.001"))
    text = f"{number:,.3f}".rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def format_date(value: date | datetime) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.strftime("%d %b %Y, %H:%M")
    return value.strftime("%d %b %Y")
