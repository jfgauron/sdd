"""Each test uses the shop as its users do: through its real interfaces.

No test says anything about side effects: sdd sees them, and compares them with the spec.
"""

from __future__ import annotations

import pytest
from conftest import LAMP, an_order
from shop.orders import Shop
from shop.report import read_settings

ANA = {"X-Customer": "ana"}


@pytest.mark.spec("shop:FR-001")
def test_place_an_order(sdd_contract, sdd_service):
    place_order = sdd_contract("place_order")

    answer = place_order({"headers": ANA, "body": {"item": "lamp", "quantity": 2}}).expect(201)

    assert answer.headers["location"] == f"/orders/{answer.body['order_id']}"
    [sent] = sdd_service("redis").received()
    sdd_contract("order_placed")({"payload": sent["body"]}).expect("published")


@pytest.mark.spec("shop:FR-002")
@pytest.mark.parametrize(
    ("item", "quantity", "error"), [("chair", 1, "ERR-002"), ("lamp", 0, "ERR-004")]
)
def test_refuse_an_order(sdd_contract, item, quantity, error):
    place_order = sdd_contract("place_order")

    place_order({"headers": ANA, "body": {"item": item, "quantity": quantity}}).expect(error)


@pytest.mark.spec("shop:FR-003")
def test_cancel_an_order(sdd_contract, tmp_path):
    shop = Shop(tmp_path)  # the same database as the server
    cancel_order = sdd_contract("cancel_order", directory=tmp_path)
    place_order = sdd_contract("place_order", directory=tmp_path)
    late, paid = (
        place_order({"headers": ANA, "body": LAMP}).expect(201).body["order_id"] for _ in "12"
    )
    shop.pay(paid)

    given = {"headers": ANA, "query": {"reason": "too slow & late"}}
    cancel_order({**given, "path": {"order_id": late}}).expect(204)
    cancel_order({**given, "path": {"order_id": paid}}).expect("ERR-003")

    assert (shop.find(late).status, shop.find(late).reason) == ("cancelled", "too slow & late")


@pytest.mark.spec("shop:FR-004")
def test_find_an_order(sdd_contract):
    find_order = sdd_contract("find_order")

    answer = find_order({"variables": {"id": an_order()}}).expect("data")

    assert answer.data["order"]["status"] == "pending"
    find_order({"variables": {"id": "nope"}}).expect("ERR-001")


@pytest.mark.spec("shop-rpc:FR-001")
def test_get_an_order(sdd_contract, tmp_path):
    order = order_in(tmp_path, "ana")
    get_order = sdd_contract("get_order", directory=tmp_path)

    answer = get_order({"request": {"order_id": order}}).expect("OK")

    assert answer.response["customer"] == "ana"
    get_order({"request": {"order_id": "nope"}}).expect("ERR-001")


@pytest.mark.spec("shop-rpc:FR-002")
def test_watch_orders(sdd_contract, tmp_path):
    mine, _, also_mine = (order_in(tmp_path, customer) for customer in ("ana", "bob", "ana"))

    watch_orders = sdd_contract("watch_orders", directory=tmp_path)
    answer = watch_orders({"request": {"customer": "ana"}}).expect("OK")

    assert [order["order_id"] for order in answer.response] == [mine, also_mine]


def order_in(directory, customer: str) -> str:
    """An order in the database, without the event that a real one sends."""
    with Shop(directory)._open() as database:
        made = database.execute(
            "INSERT INTO orders (customer, item) VALUES (?, 'lamp')", (customer,)
        )
    return f"o-{made.lastrowid}"


@pytest.mark.spec("shop:FR-005")
def test_mark_an_order_as_paid(sdd_contract, tmp_path):
    shop = Shop(tmp_path)
    order = order_in(tmp_path, "ana")
    order_paid = sdd_contract(
        "order_paid", lambda payload: shop.pay(payload["order_id"]), directory=tmp_path
    )

    order_paid({"payload": {"order_id": order}}).expect("accepted")

    assert shop.find(order).status == "paid"
    order_paid({"payload": {"order_id": order}}).expect("ERR-003")


@pytest.mark.spec("shop:FR-006")
def test_make_a_report(sdd_contract, tmp_path):
    (tmp_path / "shop.toml").write_text('currency = "EUR"\n')
    report = sdd_contract("report", directory=tmp_path)

    done = report({"day": "2026-01-31", "--title": "Sales"}).expect(0)

    assert done.stdout == "wrote reports/2026-01-31.csv\n"
    written = sdd_contract("report_file", directory=tmp_path)
    file = written({"parameters": {"day": "2026-01-31"}}).expect("written")
    assert file.content == [{"title": "Sales", "currency": "EUR"}]


@pytest.mark.spec("shop:FR-006")
def test_make_a_quiet_report_in_another_currency(sdd_contract):
    given = {"day": "2026-01-31", "--quiet": True, "environment": {"SHOP_CURRENCY": "CAD"}}

    assert sdd_contract("report")(given).expect(0).stdout == ""


@pytest.mark.spec("shop:FR-008")
def test_refuse_to_make_a_report(sdd_contract, tmp_path):
    (tmp_path / "shop.toml").write_text("currency = 3\n")
    report = sdd_contract("report", directory=tmp_path)

    report().expect(2)
    report({"day": "2026-01-31"}).expect("ERR-005")


@pytest.mark.spec("shop:FR-007")
def test_read_the_settings(sdd_contract, tmp_path):
    settings = sdd_contract("settings", read_settings, directory=tmp_path)

    settings({"content": 'currency = "EUR"\n'}).expect("accepted")
    settings({"content": 'currency = "euro"\n'}).expect("ERR-005")
    settings({"content": "currency ="}).expect("ERR-005")
