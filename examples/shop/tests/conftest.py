from __future__ import annotations

from sdd.testing import authorization, contract

LAMP = {"item": "lamp", "quantity": 1}


def login(role: str) -> dict[str, str]:
    return {"X-Customer": "ana"} if role == "customer" else {}


def an_order() -> str:
    """Place an order as a customer does; gives its ID."""
    given = {"headers": login("customer"), "body": LAMP}
    return contract("place_order")(given).expect(201).body["order_id"]


@authorization("place_order")
def place_order_as(role: str):
    return contract("place_order")({"headers": login(role), "body": LAMP})


@authorization("cancel_order")
def cancel_order_as(role: str):
    path = {"order_id": an_order()}
    return contract("cancel_order")({"headers": login(role), "path": path})


@authorization("find_order")
def find_order_as(role: str):
    return contract("find_order")({"variables": {"id": an_order()}})
