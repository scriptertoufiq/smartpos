"""Queries against `sales` and `sale_items`."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from smartpos.db.repository import BaseRepository, Row

_JOINED = (
    "SELECT s.*, c.name AS customer_name, c.phone AS customer_phone, "
    "       w.name AS warehouse_name, u.username "
    "  FROM sales s "
    "  JOIN customers c ON c.id = s.customer_id "
    "  JOIN warehouses w ON w.id = s.warehouse_id "
    "  LEFT JOIN users u ON u.id = s.user_id"
)


# What is still owed on each sale, after returns and refunds -- the same sum
# `settlement()` makes for one sale, done in the list query so a screen of
# invoices needs no query per row.
_OUTSTANDING = (
    "GREATEST(0, (s.grand_total - "
    "  (SELECT COALESCE(SUM(r.total_amount), 0) FROM sale_returns r WHERE r.sale_id = s.id)) "
    " - ((SELECT COALESCE(SUM(CASE WHEN p.direction = 'in' THEN p.amount ELSE -p.amount END), 0) "
    "     FROM customer_payments p WHERE p.reference_type = 'sale' AND p.reference_id = s.id) "
    "  - (SELECT COALESCE(SUM(p.amount), 0) FROM customer_payments p "
    "     JOIN sale_returns r ON r.id = p.reference_id "
    "     WHERE p.reference_type = 'sale_return' AND p.direction = 'out' AND r.sale_id = s.id)))"
)


class SaleRepository(BaseRepository):
    table = "sales"

    def get(self, sale_id: int, conn: Any = None) -> Row | None:
        return self.fetch_one(f"{_JOINED} WHERE s.id = %s", (sale_id,), conn)

    def get_by_invoice(self, invoice_no: str, conn: Any = None) -> Row | None:
        return self.fetch_one(f"{_JOINED} WHERE s.invoice_no = %s", (invoice_no,), conn)

    def list(self, date_from: date | None = None, date_to: date | None = None,
             customer_id: int | None = None, warehouse_id: int | None = None,
             status: str | None = "completed", user_id: int | None = None,
             limit: int = 200, conn: Any = None) -> list[Row]:
        sql = [_JOINED.replace("SELECT s.*,", f"SELECT s.*, {_OUTSTANDING} AS outstanding,", 1),
               "WHERE 1 = 1"]
        params: list[Any] = []
        if status is not None:
            sql.append("AND s.status = %s")
            params.append(status)
        if date_from is not None:
            sql.append("AND s.sale_date >= %s")
            params.append(date_from)
        if date_to is not None:
            sql.append("AND s.sale_date < %s + INTERVAL 1 DAY")
            params.append(date_to)
        if customer_id is not None:
            sql.append("AND s.customer_id = %s")
            params.append(customer_id)
        if warehouse_id is not None:
            sql.append("AND s.warehouse_id = %s")
            params.append(warehouse_id)
        if user_id is not None:
            sql.append("AND s.user_id = %s")
            params.append(user_id)
        sql.append("ORDER BY s.sale_date DESC, s.id DESC LIMIT %s")
        params.append(limit)
        return self.fetch_all(" ".join(sql), tuple(params), conn)

    def held(self, warehouse_id: int | None = None, conn: Any = None) -> list[Row]:
        sql = [_JOINED, "WHERE s.status = 'held'"]
        params: list[Any] = []
        if warehouse_id is not None:
            sql.append("AND s.warehouse_id = %s")
            params.append(warehouse_id)
        sql.append("ORDER BY s.sale_date DESC")
        return self.fetch_all(" ".join(sql), tuple(params), conn)

    def lock(self, sale_id: int, conn: Any) -> Row | None:
        """Re-read one sale holding a row lock until the transaction ends.

        Every write that depends on a sale's status or what is left to pay
        takes this first, so two tills cannot both act on the same figures.
        """
        return self.fetch_one(
            "SELECT * FROM sales WHERE id = %s FOR UPDATE", (sale_id,), conn)

    def lock_open_for_customer(self, customer_id: int, conn: Any) -> list[Row]:
        """Completed sales of a customer not yet fully paid, oldest first, locked."""
        return self.fetch_all(
            "SELECT * FROM sales WHERE customer_id = %s AND status = 'completed' "
            "AND payment_status <> 'paid' ORDER BY sale_date, id FOR UPDATE",
            (customer_id,), conn)

    def settlement(self, sale_id: int, conn: Any = None) -> dict[str, Decimal]:
        """The figures that decide what is still owed on one sale.

        returned: value of goods brought back against it.
        paid:     net money received against the sale itself.
        refunded: cash handed back for its returns.
        """
        row = self.fetch_one(
            "SELECT s.grand_total, "
            "  (SELECT COALESCE(SUM(r.total_amount), 0) FROM sale_returns r "
            "    WHERE r.sale_id = s.id) AS returned, "
            "  (SELECT COALESCE(SUM(CASE WHEN p.direction = 'in' THEN p.amount "
            "          ELSE -p.amount END), 0) FROM customer_payments p "
            "    WHERE p.reference_type = 'sale' AND p.reference_id = s.id) AS paid, "
            "  (SELECT COALESCE(SUM(p.amount), 0) FROM customer_payments p "
            "     JOIN sale_returns r ON r.id = p.reference_id "
            "    WHERE p.reference_type = 'sale_return' AND p.direction = 'out' "
            "      AND r.sale_id = s.id) AS refunded "
            "  FROM sales s WHERE s.id = %s", (sale_id,), conn)
        if row is None:
            return {}
        return {key: Decimal(str(row[key] or 0))
                for key in ("grand_total", "returned", "paid", "refunded")}

    def paid_total(self, sale_id: int, conn: Any = None) -> Decimal:
        value = self.fetch_value(
            "SELECT COALESCE(SUM(CASE WHEN direction = 'in' THEN amount "
            "ELSE -amount END), 0) AS n FROM customer_payments "
            "WHERE reference_type = 'sale' AND reference_id = %s", (sale_id,), conn)
        return Decimal(str(value or 0))


class SaleItemRepository(BaseRepository):
    table = "sale_items"

    def for_sale(self, sale_id: int, conn: Any = None) -> list[Row]:
        return self.fetch_all(
            "SELECT i.*, p.sku, p.name AS product_name, p.barcode, "
            "       u.short_name AS unit_name "
            "  FROM sale_items i "
            "  JOIN products p ON p.id = i.product_id "
            "  LEFT JOIN units u ON u.id = p.unit_id "
            " WHERE i.sale_id = %s ORDER BY i.id", (sale_id,), conn)

    def delete_for_sale(self, sale_id: int, conn: Any) -> int:
        return self.execute("DELETE FROM sale_items WHERE sale_id = %s",
                            (sale_id,), conn)
