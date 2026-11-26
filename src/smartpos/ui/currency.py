"""The currency symbol every screen shows.

It comes from the Settings screen (the `settings` table), not from .env, so a
change made there reaches every view. .env is only the fallback for when the
database cannot be read.
"""

from __future__ import annotations

from smartpos.config import get_settings
from smartpos.core.exceptions import SmartPOSError
from smartpos.services.settings_service import SettingsService


def currency_symbol() -> str:
    try:
        return SettingsService().currency() or get_settings().currency_symbol
    except SmartPOSError:
        return get_settings().currency_symbol
