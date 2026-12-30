"""Jedyne miejsce, w którym asystent czyta dane magazynowe.

Zapytania są sparametryzowane, mają LIMIT i korzystają tylko z widoków `assistant.*`.
Metody zwracają typy proste, gotowe do zamiany na JSON.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Engine, text


def _jsonable(value: Any) -> Any:
    """Zamienia typy z bazy (Decimal, datetime) na typy zrozumiałe dla JSON."""
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, datetime):
        return value.isoformat(timespec="minutes")
    if isinstance(value, date):
        return value.isoformat()
    return value


def _rows(result: Any) -> list[dict[str, Any]]:
    return [{k: _jsonable(v) for k, v in row.items()} for row in result.mappings()]


class WmsRepository:
    """Zapytania tylko do odczytu na widokach asystenta."""

    MAX_ROWS = 25  # górny limit wierszy zwracanych do modelu

    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    def _query(self, sql: str, **params: Any) -> list[dict[str, Any]]:
        with self.engine.connect() as conn:
            return _rows(conn.execute(text(sql), params))

    def list_warehouses(self) -> list[dict[str, Any]]:
        return self._query("SELECT code, name, city, country, area_m2 FROM assistant.v_warehouses ORDER BY code")

    def find_products(self, query: str, limit: int = 10) -> list[dict[str, Any]]:
        """Wyszukuje towary po fragmencie nazwy lub SKU (bez rozróżniania wielkości liter).

        Każde słowo zapytania musi wystąpić w nazwie lub SKU, np. "pralka nordis 800"
        znajdzie "Pralka Nordis WX-800 8 kg".
        """
        words = [w for w in query.lower().split() if w][:6]
        if not words:
            return []
        conditions = " AND ".join(
            f"(lower(name) LIKE :w{i} OR lower(sku) LIKE :w{i})" for i in range(len(words))
        )
        params = {f"w{i}": f"%{w}%" for i, w in enumerate(words)}
        return self._query(
            f"SELECT sku, name, category, brand, abc_class FROM assistant.v_products "
            f"WHERE {conditions} ORDER BY sku LIMIT :limit",
            limit=min(limit, self.MAX_ROWS),
            **params,
        )

    def get_product(self, sku: str) -> dict[str, Any] | None:
        rows = self._query("SELECT * FROM assistant.v_products WHERE sku = :sku", sku=sku.upper())
        return rows[0] if rows else None

    def get_stock_level(self, sku: str, warehouse_code: str | None = None) -> dict[str, Any]:
        """Stan towaru: suma dostępna, zablokowana, rozbicie na magazyny i lokacje."""
        product = self.get_product(sku)
        if product is None:
            return {"found": False, "sku": sku, "message": f"Nie ma towaru o SKU {sku}."}
        params: dict[str, Any] = {"sku": product["sku"], "wh": warehouse_code}
        wh_filter = "AND warehouse_code = :wh" if warehouse_code else ""
        per_warehouse = self._query(
            f"""
            SELECT warehouse_code,
                   sum(quantity) FILTER (WHERE NOT location_blocked) AS available_qty,
                   coalesce(sum(quantity) FILTER (WHERE location_blocked), 0) AS blocked_qty,
                   count(*) AS locations
            FROM assistant.v_stock
            WHERE sku = :sku {wh_filter}
            GROUP BY warehouse_code ORDER BY warehouse_code
            """,
            **params,
        )
        locations = self._query(
            f"""
            SELECT warehouse_code, location_code, quantity, location_blocked, block_reason, lot
            FROM assistant.v_stock
            WHERE sku = :sku {wh_filter}
            ORDER BY warehouse_code, location_code
            LIMIT {self.MAX_ROWS}
            """,
            **params,
        )
        for row in per_warehouse:
            row["available_qty"] = row["available_qty"] or 0
        return {
            "found": True,
            "product": product,
            "total_available_qty": sum(r["available_qty"] for r in per_warehouse),
            "total_blocked_qty": sum(r["blocked_qty"] for r in per_warehouse),
            "by_warehouse": per_warehouse,
            "locations": locations,
        }

    def get_location_occupancy(
        self,
        warehouse_code: str | None = None,
        zone_code: str | None = None,
        location_type: str | None = None,
    ) -> list[dict[str, Any]]:
        """Zajętość lokacji per magazyn i strefa (z filtrami)."""
        conditions: list[str] = []
        params: dict[str, Any] = {}
        if warehouse_code:
            conditions.append("warehouse_code = :wh")
            params["wh"] = warehouse_code
        if zone_code:
            conditions.append("zone_code = :zone")
            params["zone"] = zone_code
        if location_type:
            conditions.append("location_type = :ltype")
            params["ltype"] = location_type
        where = ("WHERE " + " AND ".join(conditions)) if conditions else ""
        return self._query(
            f"SELECT * FROM assistant.v_location_occupancy {where} "
            f"ORDER BY warehouse_code, zone_code LIMIT {self.MAX_ROWS}",
            **params,
        )

    def get_order_status(self, order_number: int, include_lines: bool = True) -> dict[str, Any]:
        """Nagłówek zamówienia + (opcjonalnie) linie z analizą braków + wysyłka."""
        header = self._query("SELECT * FROM assistant.v_orders WHERE order_number = :n", n=order_number)
        if not header:
            return {"found": False, "order_number": order_number,
                    "message": f"Zamówienie {order_number} nie istnieje."}
        result: dict[str, Any] = {"found": True, "order": header[0]}
        if include_lines:
            result["lines"] = self._query(
                "SELECT * FROM assistant.v_order_lines WHERE order_number = :n ORDER BY line_no", n=order_number
            )
        shipment = self._query("SELECT * FROM assistant.v_shipments WHERE order_number = :n", n=order_number)
        result["shipment"] = shipment[0] if shipment else None
        return result

    def find_orders(
        self,
        status: str | None = None,
        warehouse_code: str | None = None,
        priority: str | None = None,
        due_before: date | None = None,
        limit: int = 20,
    ) -> dict[str, Any]:
        """Zamówienia spełniające filtry: łączna liczba, rozbicie na statusy i powody wstrzymania
        (liczone na CAŁYM zbiorze) oraz lista (ucięta do `limit`).

        Rozbicie liczy baza, a nie model: wcześniej model sam "przeliczał" powody na uciętej
        liście 10 zamówień i podawał błędne liczby — wykryła to ewaluacja (przypadek D09).
        """
        conditions: list[str] = []
        params: dict[str, Any] = {}
        if status:
            conditions.append("status = :status")
            params["status"] = status
        if warehouse_code:
            conditions.append("warehouse_code = :wh")
            params["wh"] = warehouse_code
        if priority:
            conditions.append("priority = :priority")
            params["priority"] = priority
        if due_before:
            conditions.append("due_date <= :due")
            params["due"] = due_before
        where = ("WHERE " + " AND ".join(conditions)) if conditions else ""
        total = self._query(f"SELECT count(*) AS n FROM assistant.v_orders {where}", **params)[0]["n"]
        by_status = self._query(
            f"SELECT status, count(*) AS orders FROM assistant.v_orders {where} GROUP BY status ORDER BY 2 DESC",
            **params,
        )
        by_hold_reason = self._query(
            f"SELECT hold_reason, count(*) AS orders FROM assistant.v_orders {where} "
            f"{'AND' if where else 'WHERE'} hold_reason IS NOT NULL GROUP BY hold_reason ORDER BY 2 DESC",
            **params,
        )
        orders = self._query(
            f"""
            SELECT order_number, warehouse_code, customer_name, status, priority, due_date,
                   hold_reason, line_count, qty_ordered, qty_picked
            FROM assistant.v_orders {where}
            ORDER BY due_date, order_number
            LIMIT :limit
            """,
            limit=min(limit, self.MAX_ROWS),
            **params,
        )
        return {"total_count": total, "by_status": by_status, "by_hold_reason": by_hold_reason,
                "returned": len(orders), "orders": orders}

    def get_inbound_deliveries(
        self,
        warehouse_code: str | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
        status: str | None = None,
    ) -> list[dict[str, Any]]:
        """Zapowiedziane dostawy (ASN) w zakresie dat (daty liczone w czasie lokalnym)."""
        conditions: list[str] = []
        params: dict[str, Any] = {}
        if warehouse_code:
            conditions.append("warehouse_code = :wh")
            params["wh"] = warehouse_code
        if date_from:
            conditions.append("(expected_at AT TIME ZONE 'Europe/Warsaw')::date >= :dfrom")
            params["dfrom"] = date_from
        if date_to:
            conditions.append("(expected_at AT TIME ZONE 'Europe/Warsaw')::date <= :dto")
            params["dto"] = date_to
        if status:
            conditions.append("status = :status")
            params["status"] = status
        where = ("WHERE " + " AND ".join(conditions)) if conditions else ""
        return self._query(
            f"SELECT * FROM assistant.v_inbound {where} ORDER BY expected_at LIMIT {self.MAX_ROWS}", **params
        )

    def ping(self) -> bool:
        """Sprawdza, czy baza odpowiada (używane przez endpoint /ready)."""
        with self.engine.connect() as conn:
            return conn.execute(text("SELECT 1")).scalar() == 1
