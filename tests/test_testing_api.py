"""Unit tests for the comparison of side effects, and for the contract guard."""

from __future__ import annotations

import pytest

from sdd import Spec
from sdd.effects import Effects, TableChange, Use, compare, judge
from sdd.model import SideEffects
from sdd.testing import ContractGuard, to_jsonable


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
    seen = Effects(
        db=[TableChange("orders", +1), TableChange("carts", -2)],
        events=["OrderPlaced"],
        calls=[("inventory", "reserve"), ("inventory", "reserve")],
        cache_invalidations=["cart:42"],
    )
    assert compare(expected, seen) == []


def test_missing_wrong_and_undeclared_effects_are_reported():
    expected = effects_spec({"db": {"orders": 1}, "events": ["OrderPlaced"]})
    seen = Effects(
        db=[TableChange("orders", 2), TableChange("audit", 1)],
        calls=[("mailer", "send")],
        cache_invalidations=["cart:1"],
        unexplained=["a connection to 10.0.0.1:80", "a connection to 10.0.0.1:80"],
    )
    assert compare(expected, seen) == [
        "`orders`: expected +1 rows, seen +2 rows",
        "undeclared change to `audit`: +1 rows",
        "expected event `OrderPlaced`, not emitted",
        "undeclared external call `mailer.send`",
        "undeclared cache invalidation `cart:1`",
        "unexplained: a connection to 10.0.0.1:80",
    ]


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
    seen = Effects(
        events=["Placed", "Placed", "LinePriced", "Seen", "Seen", "Seen"],
        calls=[("mailer", "send"), ("inventory", "reserve"), ("audit", "log")],
    )
    assert compare(expected, seen) == [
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
    assert compare(SideEffects(), Effects(events=["Any"])) == ["undeclared event `Any`"]


def test_each_use_is_judged_by_how_it_ended():
    expected = effects_spec({"events": ["Placed"]})
    placed, nothing = Effects(events=["Placed"]), Effects()

    def verdict(*uses: tuple[bool, Effects]) -> tuple[list[str], bool]:
        found = judge(expected, [Use("shop:place", failed, did) for failed, did in uses])
        return found.problems, found.proven

    assert verdict((False, placed)) == ([], True)
    assert verdict((False, placed), (False, placed)) == ([], True)
    assert verdict((False, placed), (True, nothing)) == ([], True)
    assert verdict((True, nothing)) == ([], False)
    assert verdict() == ([], False)
    assert verdict((False, nothing)) == (["expected event `Placed`, not emitted"], False)
    assert verdict((False, placed), (True, placed)) == (
        ["a use that failed: undeclared event `Placed`"],
        False,
    )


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
