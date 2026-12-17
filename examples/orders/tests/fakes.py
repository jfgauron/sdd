"""In-memory doubles for the rules and the performance budget, which need no real service."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from orders.domain import Line, Order
from orders.service import OrderService


@dataclass
class Memory:
    """Everything that the service uses."""

    carts: dict[str, list[Line]] = field(default_factory=dict)
    orders: dict[str, Order] = field(default_factory=dict)

    def create(self, lines: list[Line]) -> str:
        cart_id = str(uuid.uuid4())
        self.carts[cart_id] = list(lines)
        return cart_id

    def lines(self, customer_id: str, cart_id: str) -> list[Line]:
        return self.carts.get(cart_id, [])

    def empty(self, customer_id: str, cart_id: str) -> None:
        self.carts[cart_id] = []

    def add(self, order: Order) -> None:
        self.orders[str(order.id)] = order

    update = add

    def get(self, order_id: str) -> Order | None:
        return self.orders.get(str(order_id))

    def find_by_idempotency_key(self, customer_id: str, key: str) -> Order | None:
        return next((o for o in self.orders.values() if o.idempotency_key == key), None)

    def reserve(self, sku: str, quantity: int) -> None: ...
    def release(self, sku: str, quantity: int) -> None: ...
    def publish(self, name: str, payload: dict[str, Any]) -> None: ...
    def invalidate(self, key: str) -> None: ...

    def service(self) -> OrderService:
        return OrderService(carts=self, orders=self, inventory=self, events=self, cache=self)
