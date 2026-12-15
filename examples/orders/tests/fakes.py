"""In-memory test doubles. Each one reports its side effects to an sdd Effects recorder."""

from __future__ import annotations

import uuid
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from orders.domain import Line, Order
from orders.service import InventoryUnavailable, OrderService, OutOfStock

from sdd.testing import Effects


class FakeCarts:
    def __init__(self, effects: Effects) -> None:
        self.effects = effects
        self._carts: dict[str, tuple[str, list[Line]]] = {}

    def create(self, customer_id: str, lines: list[Line]) -> str:
        cart_id = str(uuid.uuid4())
        self._carts[cart_id] = (customer_id, list(lines))
        return cart_id

    def lines(self, customer_id: str, cart_id: str) -> list[Line]:
        owner, lines = self._carts.get(cart_id, (None, []))
        return list(lines) if owner == customer_id else []

    def empty(self, customer_id: str, cart_id: str) -> None:
        self._carts[cart_id] = (customer_id, [])
        self.effects.db("carts", "emptied")


class FakeOrders:
    def __init__(self, effects: Effects) -> None:
        self.effects = effects
        self._orders: dict[str, Order] = {}

    def add(self, order: Order) -> None:
        self._orders[str(order.id)] = order
        self.effects.db("orders", +1)
        self.effects.db("order_lines", len(order.lines))

    def update(self, order: Order) -> None:
        self._orders[str(order.id)] = order
        self.effects.db("orders", "updated")

    def get(self, order_id: str) -> Order | None:
        return self._orders.get(str(order_id))

    def find_by_idempotency_key(self, customer_id: str, key: str) -> Order | None:
        for order in self._orders.values():
            if order.customer_id == customer_id and order.idempotency_key == key:
                return order
        return None


class FakeInventory:
    def __init__(self, effects: Effects) -> None:
        self.effects = effects
        self.stock: dict[str, int] = {}
        self.reserved: defaultdict[str, int] = defaultdict(int)
        self.available = True

    def reserve(self, sku: str, quantity: int) -> None:
        self.effects.call("inventory", "reserve")
        if not self.available:
            raise InventoryUnavailable()
        if self.stock.get(sku, 0) - self.reserved[sku] < quantity:
            raise OutOfStock(sku)
        self.reserved[sku] += quantity

    def release(self, sku: str, quantity: int) -> None:
        self.effects.call("inventory", "release")
        self.reserved[sku] -= quantity


class FakeEvents:
    def __init__(self, effects: Effects) -> None:
        self.effects = effects
        self.published: list[tuple[str, dict[str, Any]]] = []

    def publish(self, name: str, payload: dict[str, Any]) -> None:
        self.published.append((name, payload))
        self.effects.event(name)


class FakeCache:
    def __init__(self, effects: Effects) -> None:
        self.effects = effects

    def invalidate(self, key: str) -> None:
        self.effects.cache_invalidated(key)


@dataclass
class World:
    carts: FakeCarts
    orders: FakeOrders
    inventory: FakeInventory
    events: FakeEvents
    cache: FakeCache
    service: OrderService


def make_world(effects: Effects | None = None) -> World:
    effects = effects if effects is not None else Effects()
    carts, orders = FakeCarts(effects), FakeOrders(effects)
    inventory, events, cache = FakeInventory(effects), FakeEvents(effects), FakeCache(effects)
    service = OrderService(
        carts=carts, orders=orders, inventory=inventory, events=events, cache=cache
    )
    return World(carts, orders, inventory, events, cache, service)
