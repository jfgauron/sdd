from __future__ import annotations

from typing import Any, Protocol

from .domain import (
    MAX_QUANTITY,
    MIN_QUANTITY,
    PERMISSIONS,
    Line,
    Order,
    OrderError,
    initial_status,
)


def authorize(role: str, operation: str) -> None:
    if operation not in PERMISSIONS.get(role, set()):
        raise OrderError("FORBIDDEN", f"role {role!r} may not {operation}")


class OutOfStock(Exception):
    pass


class InventoryUnavailable(Exception):
    pass


class Carts(Protocol):
    def lines(self, customer_id: str, cart_id: str) -> list[Line]: ...
    def empty(self, customer_id: str, cart_id: str) -> None: ...


class Orders(Protocol):
    def add(self, order: Order) -> None: ...
    def update(self, order: Order) -> None: ...
    def get(self, order_id: str) -> Order | None: ...
    def find_by_idempotency_key(self, customer_id: str, key: str) -> Order | None: ...


class Inventory(Protocol):
    def reserve(self, sku: str, quantity: int) -> None: ...
    def release(self, sku: str, quantity: int) -> None: ...


class Events(Protocol):
    def publish(self, name: str, payload: dict[str, Any]) -> None: ...


class Cache(Protocol):
    def invalidate(self, key: str) -> None: ...


class OrderService:
    def __init__(
        self, *, carts: Carts, orders: Orders, inventory: Inventory, events: Events, cache: Cache
    ) -> None:
        self.carts = carts
        self.orders = orders
        self.inventory = inventory
        self.events = events
        self.cache = cache

    def place_order(
        self,
        customer_id: str,
        cart_id: str,
        shipping_address: dict[str, str],
        payment_method_id: str,
        idempotency_key: str | None = None,
        role: str = "customer",
    ) -> Order:
        authorize(role, "place_order")
        if idempotency_key is not None:
            existing = self.orders.find_by_idempotency_key(customer_id, idempotency_key)
            if existing is not None:
                return existing

        lines = self.carts.lines(customer_id, cart_id)
        if not lines:
            raise OrderError("CART_EMPTY", "the cart is empty")
        for line in lines:
            if not MIN_QUANTITY <= line.quantity <= MAX_QUANTITY:
                raise OrderError("INVALID_QUANTITY", f"{line.sku}: quantity {line.quantity}")

        reserved: list[Line] = []
        try:
            for line in lines:
                self.inventory.reserve(line.sku, line.quantity)
                reserved.append(line)
        except (OutOfStock, InventoryUnavailable) as exc:
            for line in reserved:
                self.inventory.release(line.sku, line.quantity)
            if isinstance(exc, OutOfStock):
                raise OrderError("OUT_OF_STOCK", "not enough stock") from exc
            raise OrderError("DEPENDENCY_UNAVAILABLE", "inventory is unavailable") from exc

        order = Order(
            customer_id=customer_id,
            lines=list(lines),
            status="pending",
            idempotency_key=idempotency_key,
        )
        order.status = initial_status(order.total_cents)
        self.orders.add(order)
        self.carts.empty(customer_id, cart_id)
        self.events.publish("OrderPlaced", {"order_id": str(order.id)})
        self.cache.invalidate(f"cart:{customer_id}")
        return order

    def cancel_order(
        self,
        customer_id: str,
        order_id: str,
        reason: str | None = None,
        role: str = "customer",
    ) -> Order:
        authorize(role, "cancel_order")
        order = self.orders.get(order_id)
        owns_it = order is not None and order.customer_id == customer_id
        if order is None or (role == "customer" and not owns_it):
            raise OrderError("ORDER_NOT_FOUND", "order not found")
        if order.status not in ("pending", "awaiting_approval"):
            raise OrderError("ORDER_NOT_CANCELLABLE", f"order is {order.status}")
        order.transition_to("cancelled")
        self.orders.update(order)
        for line in order.lines:
            self.inventory.release(line.sku, line.quantity)
        self.events.publish("OrderCancelled", {"order_id": str(order.id), "reason": reason})
        self.cache.invalidate(f"order:{order.id}")
        return order
