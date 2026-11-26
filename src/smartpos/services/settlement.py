"""What is still owed on one invoice, and the cached status that reflects it.

Sales and purchases each cache `paid_amount` and `payment_status` so lists need
no subquery per row. Every path that moves money against an invoice, or changes
what the invoice is worth (a return), ends by calling one of the `refresh_*`
functions here, so the cache cannot drift from the payment rows.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from smartpos.core.constants import PaymentStatus

MONEY = Decimal("0.01")
ZERO = Decimal("0.00")


def status_for(paid: Decimal, owed: Decimal) -> PaymentStatus:
    """Status from net money received and what the invoice is now worth.

    An invoice worth nothing (a 100% discount, or everything returned) owes
    nothing, so it is paid.
    """
    if paid >= owed:
        return PaymentStatus.PAID
    if paid <= ZERO:
        return PaymentStatus.DUE
    return PaymentStatus.PARTIAL


def sale_outstanding(parts: dict[str, Decimal]) -> Decimal:
    """Left to pay on a sale: its value after returns, less net money taken.

    A cash refund for a return is money given back, so it counts against what
    was received; a due-adjustment return simply lowers what is owed.
    """
    owed = parts["grand_total"] - parts["returned"]
    received = parts["paid"] - parts["refunded"]
    return (owed - received).quantize(MONEY)


def customer_due(parts: dict[str, Decimal]) -> Decimal:
    """A customer's whole balance from `CustomerRepository.balance_parts`."""
    return (parts["opening"] + parts["sales"] - parts["returns"]
            - parts["received"] + parts["refunded"]).quantize(MONEY)


def supplier_payable(parts: dict[str, Decimal]) -> Decimal:
    """What the shop owes a supplier from `SupplierRepository.balance_parts`."""
    return (parts["opening"] + parts["purchases"]
            - parts["paid"] + parts["refunded"]).quantize(MONEY)


def refresh_sale(sales: Any, sale_id: int, conn: Any) -> Decimal:
    """Rewrite a sale's cached payment figures; return what is still owed."""
    parts = sales.settlement(sale_id, conn)
    owed = (parts["grand_total"] - parts["returned"]).quantize(MONEY)
    received = (parts["paid"] - parts["refunded"]).quantize(MONEY)
    sales.update(sale_id, {
        "paid_amount": parts["paid"].quantize(MONEY),
        "payment_status": str(status_for(received, owed)),
    }, conn)
    return max(ZERO, sale_outstanding(parts))


def refresh_purchase(purchases: Any, purchase: dict, conn: Any) -> Decimal:
    """Rewrite a purchase's cached payment figures; return what is still owed."""
    paid = purchases.paid_total(purchase["id"], conn).quantize(MONEY)
    grand_total = Decimal(str(purchase["grand_total"])).quantize(MONEY)
    purchases.update(purchase["id"], {
        "paid_amount": paid,
        "payment_status": str(status_for(paid, grand_total)),
    }, conn)
    return max(ZERO, grand_total - paid)
