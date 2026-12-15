"""Unit tests for sdd.testing: the effects recorder and the contract guard."""

from __future__ import annotations

import pytest

from sdd import Spec
from sdd.model import SideEffects
from sdd.testing import ContractGuard, Effects, compare_side_effects, to_jsonable


def effects_spec(side_effects: dict) -> SideEffects:
    return SideEffects.model_validate(side_effects)


def test_matching_effects_have_no_problems():
    expected = effects_spec(
        {
            "db": {"orders": 1, "carts": "emptied"},
            "events": ["OrderPlaced"],
            "external_calls": [{"service": "inventory", "operation": "reserve", "count": "any"}],
            "cache_invalidated": ["cart:{customer_id}"],
        }
    )
    recorded = Effects()
    recorded.db("orders", +1)
    recorded.db("carts", "emptied")
    recorded.event("OrderPlaced")
    recorded.call("inventory", "reserve")
    recorded.call("inventory", "reserve")
    recorded.cache_invalidated("cart:42")
    assert compare_side_effects(expected, recorded) == []


def test_missing_wrong_and_undeclared_effects_are_reported():
    expected = effects_spec({"db": {"orders": 1}, "events": ["OrderPlaced"]})
    recorded = Effects()
    recorded.db("orders", 2)
    recorded.db("audit", 1)
    recorded.call("mailer", "send")
    recorded.cache_invalidated("cart:1")
    problems = compare_side_effects(expected, recorded)
    assert "`orders`: expected +1 rows, recorded +2" in problems
    assert "undeclared change to `audit`: 1" in problems
    assert "expected event `OrderPlaced`, not emitted" in problems
    assert "undeclared external call `mailer.send`" in problems
    assert "undeclared cache invalidation `cart:1`" in problems


def test_counts_are_exact_unless_any():
    expected = effects_spec(
        {
            "events": [
                "Placed",
                {"name": "LinePriced", "count": 2},
                {"name": "Seen", "count": "any"},
            ],
            "external_calls": [
                {"service": "mailer", "operation": "send"},
                {"service": "inventory", "operation": "reserve", "count": 3},
                {"service": "audit", "operation": "log", "count": "any"},
            ],
        }
    )
    recorded = Effects()
    for name in ["Placed", "Placed", "LinePriced", "Seen", "Seen", "Seen"]:
        recorded.event(name)
    for call in [("mailer", "send"), ("inventory", "reserve"), ("audit", "log")]:
        recorded.call(*call)
    assert compare_side_effects(expected, recorded) == [
        "event `Placed`: expected 1, emitted 2",
        "event `LinePriced`: expected 2, emitted 1",
        "external call `inventory.reserve`: expected 3, made 1",
    ]


@pytest.mark.parametrize(
    "side_effects, message",
    [
        ({"events": ["A", {"name": "A", "count": 2}]}, "event `A` is listed twice"),
        (
            {"external_calls": [{"service": "s", "operation": "o"}] * 2},
            "external call `s.o` is listed twice",
        ),
        ({"events": [{"name": "A", "count": 0}]}, "greater than or equal to 1"),
        ({"events": [{"name": "A", "count": "some"}]}, "'any'"),
    ],
)
def test_invalid_counts_are_rejected(side_effects, message):
    with pytest.raises(ValueError, match=message):
        effects_spec(side_effects)


def test_empty_side_effects_mean_none_allowed():
    recorded = Effects()
    recorded.event("Anything")
    assert compare_side_effects(SideEffects(), recorded) == ["undeclared event `Anything`"]


def test_verify_without_requirement_explains_what_to_do():
    with pytest.raises(AssertionError, match="mark the test"):
        Effects().verify()


@pytest.fixture
def spec(spec_data) -> Spec:
    spec_data["contracts"]["do_thing"].update(
        input={"type": "object", "properties": {"n": {"type": "integer"}}},
        output={"type": "object", "required": ["id"], "properties": {"id": {"type": "string"}}},
    )
    spec_data["errors"]["ERR-002"] = {"title": "Other", "code": "OTHER", "when": "Other."}
    return Spec.model_validate(spec_data)


class Coded(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def test_guard_passes_valid_calls(spec):
    guard = ContractGuard(spec, "do_thing", lambda n, user: {"id": f"{user}-{n}"})
    assert guard({"n": 1}, user="u") == {"id": "u-1"}


def test_guard_rejects_bad_output(spec):
    guard = ContractGuard(spec, "do_thing", lambda n: {"id": 5})
    with pytest.raises(AssertionError, match="output violates its schema"):
        guard({"n": 1})


def test_guard_rejects_undeclared_errors(spec):
    def fn(n):
        raise Coded("OTHER")

    with pytest.raises(AssertionError, match="does not declare"):
        ContractGuard(spec, "do_thing", fn)({"n": 1})


def test_guard_rejects_errors_outside_the_catalog(spec):
    def fn(n):
        raise KeyError("boom")

    with pytest.raises(AssertionError, match="not in the spec's error catalog"):
        ContractGuard(spec, "do_thing", fn)({"n": 1})


def test_guard_raises_helper(spec):
    def fn(n):
        raise Coded("NOPE")

    guard = ContractGuard(spec, "do_thing", fn)
    with guard.raises("ERR-001"):
        guard({"n": 1})
    with pytest.raises(AssertionError, match="nothing was raised"):
        with guard.raises("ERR-001"):
            pass


def test_to_jsonable_handles_common_types():
    import dataclasses
    import uuid
    from datetime import UTC, datetime

    @dataclasses.dataclass
    class Thing:
        id: uuid.UUID
        at: datetime

    value = Thing(uuid.UUID(int=1), datetime(2026, 1, 1, tzinfo=UTC))
    assert to_jsonable(value) == {
        "id": "00000000-0000-0000-0000-000000000001",
        "at": "2026-01-01T00:00:00+00:00",
    }
