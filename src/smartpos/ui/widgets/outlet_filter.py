"""The outlet filter shared by the list screens.

Every list that can be narrowed to one outlet uses this, starts on the outlet
chosen in the top bar, and follows it when it changes -- so "the outlet" means
the same thing on every screen. "All outlets" stays one click away.
"""

from __future__ import annotations

from PyQt5.QtWidgets import QComboBox

from smartpos.core.logging import get_logger
from smartpos.services.warehouse_service import WarehouseService

log = get_logger(__name__)

ALL_OUTLETS = "All outlets"


def build_outlet_filter(minimum_width: int = 160) -> QComboBox:
    combo = QComboBox()
    combo.setMinimumHeight(32)
    combo.setMinimumWidth(minimum_width)
    load_outlets(combo)
    return combo


def load_outlets(combo: QComboBox) -> None:
    """Refill with the open outlets, keeping the current choice if it is still there."""
    current = combo.currentData()
    combo.blockSignals(True)
    combo.clear()
    combo.addItem(ALL_OUTLETS, None)
    try:
        for warehouse in WarehouseService().list_all(active_only=True):
            combo.addItem(warehouse.name, warehouse.id)
    except Exception:
        log.exception("Could not load outlets")
    index = combo.findData(current)
    combo.setCurrentIndex(index if index >= 0 else 0)
    combo.blockSignals(False)


def select_outlet(combo: QComboBox, warehouse_id: int | None) -> bool:
    """Point the filter at one outlet without firing its change signal.

    Returns True if the selection actually changed.
    """
    index = combo.findData(warehouse_id) if warehouse_id is not None else 0
    if index < 0:
        index = 0
    if index == combo.currentIndex():
        return False
    combo.blockSignals(True)
    combo.setCurrentIndex(index)
    combo.blockSignals(False)
    return True
