"""Requirement tests. Each is marked with the spec item it verifies.

They use the real database, a fake inventory service and a real Redis (tests/wiring.yaml).
sdd compares what happened there with the `side_effects` of the requirement.
"""

import pytest
from bindings import CART, CUSTOMER, request
from orders.domain import Line, Order


@pytest.mark.spec("FR-001")
def test_place_order_for_in_stock_items(shop, place_order):
    _, database = shop
    database.fill(CUSTOMER, CART, [Line("SKU-A", 2, 2500)])

    order = place_order(request(CART), customer_id=CUSTOMER)

    assert order.status == "pending"
    assert order.total_cents == 5000
    assert database.lines(CUSTOMER, CART) == []


@pytest.mark.spec("FR-002")
def test_empty_cart_is_rejected(place_order):
    with place_order.raises("ERR-001"):
        place_order(request(CART), customer_id=CUSTOMER)


@pytest.mark.spec("FR-003")
def test_insufficient_stock_rejects_the_whole_order(shop, place_order, sdd_service):
    _, database = shop
    database.fill(CUSTOMER, CART, [Line("SKU-B", 1, 1000), Line("SKU-A", 3, 1000)])
    inventory = sdd_service("inventory")
    inventory.answer("reserve", {"status": 201}, {"status": 409})

    with place_order.raises("ERR-002"):
        place_order(request(CART), customer_id=CUSTOMER)

    assert [call["request"] for call in inventory.received()] == [
        "POST /stock/SKU-B/reservations",
        "POST /stock/SKU-A/reservations",
        "DELETE /stock/SKU-B/reservations",
    ]
    assert len(database.lines(CUSTOMER, CART)) == 2


@pytest.mark.spec("FR-004")
def test_retry_with_the_same_key_returns_the_original_order(shop, place_order):
    service, database = shop
    database.fill(CUSTOMER, CART, [Line("SKU-A", 1, 2500)])
    retry = request(CART, idempotency_key="retry-key-123")
    first = service.place_order(customer_id=CUSTOMER, **retry)

    again = place_order(retry, customer_id=CUSTOMER)

    assert again.id == first.id


@pytest.mark.spec("FR-005")
def test_cancel_a_pending_order(shop, cancel_order):
    _, database = shop
    order = Order(CUSTOMER, [Line("SKU-A", 1, 100)], "pending")
    database.add(order)

    given = {"order_id": str(order.id), "reason": "changed my mind"}
    cancelled = cancel_order(given, customer_id=CUSTOMER)

    assert cancelled.status == "cancelled"


@pytest.mark.spec("FR-005")
def test_a_shipped_order_cannot_be_cancelled(shop, cancel_order):
    _, database = shop
    order = Order(CUSTOMER, [Line("SKU-A", 1, 100)], "shipped")
    database.add(order)

    with cancel_order.raises("ERR-003"):
        cancel_order({"order_id": str(order.id)}, customer_id=CUSTOMER)

    stored = database.get(str(order.id))
    assert stored is not None and stored.status == "shipped"
