"""Bindings: how the tests generated from the spec call this implementation."""

from __future__ import annotations

from fakes import World, make_world
from orders.domain import Line, Order

from sdd.testing import Effects, authorization, performance, rule, state_machine

CUSTOMER = "customer-1"
ADDRESS = {"line1": "1 Main Street", "city": "Montreal", "country": "CA"}


def place(world: World, lines: list[Line], **extra: str) -> Order:
    cart_id = world.carts.create(CUSTOMER, lines)
    return world.service.place_order(
        customer_id=CUSTOMER,
        cart_id=cart_id,
        shipping_address=ADDRESS,
        payment_method_id="pm_test",
        **extra,
    )


def stocked_world(lines: list[Line], effects: Effects | None = None) -> World:
    world = make_world(effects)
    for line in lines:
        world.inventory.stock[line.sku] = 1_000_000
    return world


def lines_totalling(count: int, total_cents: int) -> list[Line]:
    if count == 0:
        return []
    base, remainder = divmod(total_cents, count)
    return [Line(f"SKU-{i}", 1, base + (remainder if i == 0 else 0)) for i in range(count)]


@rule("BR-001")
def approval_threshold(line_count: int, total_cents: int) -> dict[str, str]:
    lines = lines_totalling(line_count, total_cents)
    order = place(stocked_world(lines), lines)
    return {"outcome": "accepted", "status": order.status}


@rule("BR-002")
def quantity_limits(quantity: int) -> dict[str, str]:
    lines = [Line("SKU-1", quantity, 100)]
    place(stocked_world(lines), lines)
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
    world = stocked_world(lines)
    return lambda: place(world, lines)


@performance("cancel_order")
def cancel_order_timing():
    lines = [Line("SKU-1", 1, 100)]
    world = stocked_world(lines)
    orders = iter([place(world, lines) for _ in range(2_000)])
    return lambda: world.service.cancel_order(customer_id=CUSTOMER, order_id=str(next(orders).id))


@authorization("place_order")
def place_order_as(role: str, effects: Effects) -> None:
    lines = [Line("SKU-1", 1, 100)]
    place(stocked_world(lines, effects), lines, role=role)


@authorization("cancel_order")
def cancel_order_as(role: str, effects: Effects) -> None:
    lines = [Line("SKU-1", 1, 100)]
    world = stocked_world(lines, effects)
    order = place(world, lines)
    effects.clear()  # only the cancel call itself is checked
    world.service.cancel_order(customer_id=CUSTOMER, order_id=str(order.id), role=role)
