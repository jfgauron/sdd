"""What the service uses: a database, the inventory service, and Redis for events and cache."""

from __future__ import annotations

import json
import os
import socket
import sqlite3
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any
from uuid import UUID

from .domain import Line, Order
from .service import InventoryUnavailable, OrderService, OutOfStock

TABLES = """
CREATE TABLE IF NOT EXISTS carts (cart_id, customer_id, sku, quantity, unit_price_cents);
CREATE TABLE IF NOT EXISTS orders (order_id PRIMARY KEY, customer_id, status, idempotency_key);
CREATE TABLE IF NOT EXISTS order_lines (order_id, sku, quantity, unit_price_cents);
"""


class Database:
    def __init__(self, path: Path) -> None:
        self.connection = sqlite3.connect(path, isolation_level=None)
        self.connection.executescript(TABLES)

    def lines(self, customer_id: str, cart_id: str) -> list[Line]:
        rows = self.connection.execute(
            "SELECT sku, quantity, unit_price_cents FROM carts "
            "WHERE cart_id = ? AND customer_id = ?",
            (cart_id, customer_id),
        )
        return [Line(*row) for row in rows]

    def fill(self, customer_id: str, cart_id: str, lines: list[Line]) -> None:
        for line in lines:
            row = (cart_id, customer_id, line.sku, line.quantity, line.unit_price_cents)
            self.connection.execute("INSERT INTO carts VALUES (?, ?, ?, ?, ?)", row)

    def empty(self, customer_id: str, cart_id: str) -> None:
        self.connection.execute(
            "DELETE FROM carts WHERE cart_id = ? AND customer_id = ?", (cart_id, customer_id)
        )

    def add(self, order: Order) -> None:
        row = (str(order.id), order.customer_id, order.status, order.idempotency_key)
        self.connection.execute("INSERT INTO orders VALUES (?, ?, ?, ?)", row)
        for line in order.lines:
            row = (str(order.id), line.sku, line.quantity, line.unit_price_cents)
            self.connection.execute("INSERT INTO order_lines VALUES (?, ?, ?, ?)", row)

    def update(self, order: Order) -> None:
        self.connection.execute(
            "UPDATE orders SET status = ? WHERE order_id = ?", (order.status, str(order.id))
        )

    def get(self, order_id: str) -> Order | None:
        return self._find("order_id = ?", order_id)

    def find_by_idempotency_key(self, customer_id: str, key: str) -> Order | None:
        return self._find("customer_id = ? AND idempotency_key = ?", customer_id, key)

    def _find(self, condition: str, *values: str) -> Order | None:
        row = self.connection.execute(
            f"SELECT order_id, customer_id, status, idempotency_key FROM orders WHERE {condition}",
            values,
        ).fetchone()
        if row is None:
            return None
        lines = self.connection.execute(
            "SELECT sku, quantity, unit_price_cents FROM order_lines WHERE order_id = ?", row[:1]
        )
        return Order(
            row[1], [Line(*line) for line in lines], row[2], id=UUID(row[0]), idempotency_key=row[3]
        )


class InventoryClient:
    def __init__(self, url: str) -> None:
        self.url = url

    def reserve(self, sku: str, quantity: int) -> None:
        self._send("POST", sku, quantity)

    def release(self, sku: str, quantity: int) -> None:
        self._send("DELETE", sku, quantity)

    def _send(self, method: str, sku: str, quantity: int) -> None:
        url = f"{self.url}/stock/{urllib.parse.quote(sku)}/reservations?quantity={quantity}"
        try:
            urllib.request.urlopen(urllib.request.Request(url, method=method), timeout=5).close()
        except urllib.error.HTTPError as exc:
            raise (OutOfStock(sku) if exc.code == 409 else InventoryUnavailable()) from exc
        except OSError as exc:
            raise InventoryUnavailable() from exc


class Redis:
    """The two commands that the service needs; a real service would use a client library."""

    def __init__(self, url: str) -> None:
        parts = urllib.parse.urlsplit(url)
        self.address = (parts.hostname or "127.0.0.1", parts.port or 6379)

    def publish(self, name: str, payload: dict[str, Any]) -> None:
        self._send("PUBLISH", name, json.dumps(payload))

    def invalidate(self, key: str) -> None:
        self._send("DEL", key)

    def _send(self, *words: str) -> None:
        data = b"".join(b"$%d\r\n%b\r\n" % (len(w.encode()), w.encode()) for w in words)
        with socket.create_connection(self.address) as server:
            server.sendall(b"*%d\r\n%b" % (len(words), data))
            server.recv(100)


def service_from_environment(directory: Path) -> tuple[OrderService, Database]:
    database, redis = Database(directory / "orders.db"), Redis(os.environ["REDIS_URL"])
    inventory = InventoryClient(os.environ["INVENTORY_URL"])
    service = OrderService(
        carts=database, orders=database, inventory=inventory, events=redis, cache=redis
    )
    return service, database
