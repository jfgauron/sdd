"""Bindings: how the tests generated from the spec call this implementation."""

from __future__ import annotations

import tempfile
from pathlib import Path

from fakes import Memory
from orders.adapters import service_from_environment
from orders.domain import Line, Order

from sdd.testing import authorization, contract, performance, rule, state_machine

CUSTOMER = "customer-1"
CART = "00000000-0000-4000-8000-000000000001"
ADDRESS = {"line1": "1 Main Street", "city": "Montreal", "country": "CA"}


def request(cart_id: str, **extra: str) -> dict:
    return {
        "cart_id": cart_id,
        "shipping_address": ADDRESS,
        "payment_method_id": "pm_test",
        **extra,
    }


def place(memory: Memory, lines: list[Line]) -> Order:
    cart_id = memory.create(lines)
    return memory.service().place_order(customer_id=CUSTOMER, **request(cart_id))


def lines_totalling(count: int, total_cents: int) -> list[Line]:
    if count == 0:
        return []
    base, remainder = divmod(total_cents, count)
    return [Line(f"SKU-{i}", 1, base + (remainder if i == 0 else 0)) for i in range(count)]


@rule("BR-001")
def approval_threshold(line_count: int, total_cents: int) -> dict[str, str]:
    lines = lines_totalling(line_count, total_cents)
    order = place(Memory(), lines)
    return {"outcome": "accepted", "status": order.status}


@rule("BR-002")
def quantity_limits(quantity: int) -> dict[str, str]:
    lines = [Line("SKU-1", quantity, 100)]
    place(Memory(), lines)
    return {"outcome": "accepted"}


@state_machine("order")
class OrderLifecycle:
    def start(self, state: str) -> Order:
        return Order(customer_id=CUSTOMER, lines=[Line("SKU-1", 1, 100)], status=state)

    def apply(self, order: Order, target: str) -> None:
        order.transition_to(target)

    def state_of(self, order: Order) -> str:
        return order.status


@performance("place_order")
def place_order_timing():
    lines = [Line("SKU-1", 1, 100)]
    memory = Memory()
    return lambda: place(memory, lines)


@performance("cancel_order")
def cancel_order_timing():
    lines = [Line("SKU-1", 1, 100)]
    memory = Memory()
    service = memory.service()
    orders = iter([place(memory, lines) for _ in range(2_000)])
    return lambda: service.cancel_order(customer_id=CUSTOMER, order_id=str(next(orders).id))


@authorization("place_order")
def place_order_as(role: str) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        service, database = service_from_environment(Path(tmp))
        database.fill(CUSTOMER, CART, [Line("SKU-1", 1, 100)])
        place_order = contract("place_order", service.place_order, directory=tmp)
        place_order(request(CART), customer_id=CUSTOMER, role=role)


@authorization("cancel_order")
def cancel_order_as(role: str) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        service, database = service_from_environment(Path(tmp))
        order = Order(CUSTOMER, [Line("SKU-1", 1, 100)], "pending")
        database.add(order)
        cancel_order = contract("cancel_order", service.cancel_order, directory=tmp)
        cancel_order({"order_id": str(order.id)}, customer_id=CUSTOMER, role=role)
