"""What the shop does, without any interface. It keeps its orders in a SQLite database."""

from __future__ import annotations

import json
import os
import socket
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

TABLES = """
CREATE TABLE IF NOT EXISTS stock (item PRIMARY KEY, quantity);
CREATE TABLE IF NOT EXISTS orders (
    number INTEGER PRIMARY KEY, customer, item, status DEFAULT 'pending', reason DEFAULT ''
);
INSERT OR IGNORE INTO stock VALUES ('lamp', 5), ('chair', 0);
"""


class ShopError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass
class Order:
    order_id: str
    customer: str
    item: str
    status: str
    reason: str


def publish(channel: str, payload: dict[str, str]) -> None:
    """Tell the other services, with Redis. A real shop would use a client library."""
    url = urlsplit(os.environ["REDIS_URL"])
    words = [b"PUBLISH", channel.encode(), json.dumps(payload).encode()]
    data = b"".join(b"$%d\r\n%b\r\n" % (len(word), word) for word in words)
    with socket.create_connection((url.hostname, url.port)) as server:
        server.sendall(b"*%d\r\n%b" % (len(words), data))
        server.recv(100)


class Shop:
    def __init__(self, directory: Path) -> None:
        self.path = directory / "shop.db"
        with self._open() as database:
            database.executescript(TABLES)

    def _open(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path)

    def place(self, customer: str, item: str, quantity: int) -> Order:
        with self._open() as database:
            taken = database.execute(
                "UPDATE stock SET quantity = quantity - ? WHERE item = ? AND quantity >= ?",
                (quantity, item, quantity),
            )
            if taken.rowcount == 0:
                raise ShopError("SOLD_OUT")
            made = database.execute(
                "INSERT INTO orders (customer, item) VALUES (?, ?)", (customer, item)
            )
        order = self.find(f"o-{made.lastrowid}")
        publish("shop.order-placed", {"order_id": order.order_id, "item": item})
        return order

    def all(self) -> list[Order]:
        with self._open() as database:
            rows = database.execute("SELECT number, customer, item, status, reason FROM orders")
            return [Order(f"o-{number}", *rest) for number, *rest in rows]

    def find(self, order_id: str) -> Order:
        for order in self.all():
            if order.order_id == order_id:
                return order
        raise ShopError("ORDER_NOT_FOUND")

    def cancel(self, order_id: str, reason: str) -> None:
        self._change(order_id, "cancelled", reason)

    def pay(self, order_id: str) -> None:
        self._change(order_id, "paid", "")

    def _change(self, order_id: str, status: str, reason: str) -> None:
        if self.find(order_id).status == "paid":
            raise ShopError("ALREADY_PAID")
        with self._open() as database:
            database.execute(
                "UPDATE orders SET status = ?, reason = ? WHERE number = ?",
                (status, reason, order_id.removeprefix("o-")),
            )
