"""Requirement tests. Each is marked with the spec item it verifies."""

import pytest
from bindings import ADDRESS, CUSTOMER, place
from orders.domain import Line


def request(cart_id: str, **extra: str) -> dict:
    return {
        "cart_id": cart_id,
        "shipping_address": ADDRESS,
        "payment_method_id": "pm_test",
        **extra,
    }


@pytest.mark.spec("FR-001")
def test_place_order_for_in_stock_items(world, sdd_contract, sdd_effects):
    world.inventory.stock["SKU-A"] = 10
    cart_id = world.carts.create(CUSTOMER, [Line("SKU-A", 2, 2500)])
    place_order = sdd_contract("place_order", world.service.place_order)

    order = place_order(request(cart_id), customer_id=CUSTOMER)

    assert order.status == "pending"
    assert order.total_cents == 5000
    assert world.inventory.reserved["SKU-A"] == 2
    assert world.carts.lines(CUSTOMER, cart_id) == []
    sdd_effects.verify()


@pytest.mark.spec("FR-002")
def test_empty_cart_is_rejected(world, sdd_contract, sdd_effects):
    cart_id = world.carts.create(CUSTOMER, [])
    place_order = sdd_contract("place_order", world.service.place_order)

    with place_order.raises("ERR-001"):
        place_order(request(cart_id), customer_id=CUSTOMER)

    sdd_effects.verify()


@pytest.mark.spec("FR-003")
def test_insufficient_stock_rejects_the_whole_order(world, sdd_contract, sdd_effects):
    world.inventory.stock.update({"SKU-B": 5, "SKU-A": 2})
    cart_id = world.carts.create(CUSTOMER, [Line("SKU-B", 1, 1000), Line("SKU-A", 3, 1000)])
    place_order = sdd_contract("place_order", world.service.place_order)

    with place_order.raises("ERR-002"):
        place_order(request(cart_id), customer_id=CUSTOMER)

    assert not any(world.inventory.reserved.values())
    assert len(world.carts.lines(CUSTOMER, cart_id)) == 2
    sdd_effects.verify()


@pytest.mark.spec("FR-004")
def test_retry_with_the_same_key_returns_the_original_order(world, sdd_contract, sdd_effects):
    world.inventory.stock["SKU-A"] = 10
    cart_id = world.carts.create(CUSTOMER, [Line("SKU-A", 1, 2500)])
    place_order = sdd_contract("place_order", world.service.place_order)
    first = place_order(request(cart_id, idempotency_key="retry-key-123"), customer_id=CUSTOMER)
    sdd_effects.clear()

    again = place_order(request(cart_id, idempotency_key="retry-key-123"), customer_id=CUSTOMER)

    assert again.id == first.id
    sdd_effects.verify()


@pytest.mark.spec("FR-005")
def test_cancel_a_pending_order(world, sdd_contract, sdd_effects):
    world.inventory.stock["SKU-A"] = 10
    order = place(world, [Line("SKU-A", 1, 100)])
    sdd_effects.clear()
    cancel_order = sdd_contract("cancel_order", world.service.cancel_order)

    cancelled = cancel_order(
        {"order_id": str(order.id), "reason": "changed my mind"}, customer_id=CUSTOMER
    )

    assert cancelled.status == "cancelled"
    assert world.inventory.reserved["SKU-A"] == 0
    sdd_effects.verify()


@pytest.mark.spec("FR-005")
def test_a_shipped_order_cannot_be_cancelled(world, sdd_contract, sdd_effects):
    world.inventory.stock["SKU-A"] = 10
    order = place(world, [Line("SKU-A", 1, 100)])
    order.transition_to("paid")
    order.transition_to("shipped")
    sdd_effects.clear()
    cancel_order = sdd_contract("cancel_order", world.service.cancel_order)

    with cancel_order.raises("ERR-003"):
        cancel_order({"order_id": str(order.id)}, customer_id=CUSTOMER)

    assert order.status == "shipped"
    sdd_effects.assert_none()
