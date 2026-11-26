"""Pure arithmetic behind invoice settlement; runs without a database."""

from __future__ import annotations

from decimal import Decimal as D

from smartpos.core.constants import PaymentStatus
from smartpos.services.settlement import sale_outstanding, status_for


def _parts(grand="1000", returned="0", paid="0", refunded="0"):
    return {"grand_total": D(grand), "returned": D(returned),
            "paid": D(paid), "refunded": D(refunded)}


def test_a_zero_value_bill_is_paid_not_due():
    assert status_for(D("0"), D("0")) is PaymentStatus.PAID


def test_status_follows_money_received():
    assert status_for(D("0"), D("100")) is PaymentStatus.DUE
    assert status_for(D("40"), D("100")) is PaymentStatus.PARTIAL
    assert status_for(D("100"), D("100")) is PaymentStatus.PAID


def test_a_return_lowers_what_is_still_owed():
    # 1000 on credit, 400 brought back as a due adjustment: 600 left.
    assert sale_outstanding(_parts(returned="400")) == D("600.00")


def test_a_fully_returned_credit_sale_owes_nothing():
    assert sale_outstanding(_parts(returned="1000")) == D("0.00")


def test_a_cash_refund_is_money_given_back():
    # Paid 1000, returned 400 and handed 400 back: square.
    assert sale_outstanding(_parts(returned="400", paid="1000",
                                   refunded="400")) == D("0.00")
