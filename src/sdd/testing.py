"""The API test code uses with the sdd pytest plugin.

Bindings connect generated tests to your code. Register them in a conftest.py:

    from sdd.testing import performance, rule, state_machine

    @rule("BR-001")                      # one call per decision-table row
    def approval(line_count, total_cents):
        ...
        return {"outcome": "accepted", "status": order.status}   # or raise the row's error

    @state_machine("order")              # every (from, to) pair is tried
    class OrderLifecycle:
        def start(self, state): ...      # return an entity in `state`
        def apply(self, entity, target): ...   # attempt the transition; raise if refused
        def state_of(self, entity): ...  # return its current state

    @performance("place_order")          # returns the zero-argument callable to time
    def place_order_timing():
        ...
        return lambda: service.place_order(...)

    @authorization("place_order")        # one call per role in security.authz
    def place_order_as(role, effects):   # `effects` is optional
        service = make_service(effects)  # wire the recorder into your test doubles
        service.place_order(..., role=role)   # valid inputs; only the role varies

Errors are matched to the error catalog by code: by default an exception's `code`
attribute must equal an error's `code` (e.g. "CART_EMPTY") or its ID ("ERR-001").
Register `@error_code` to read codes some other way.
"""

from __future__ import annotations

import dataclasses
import importlib
import re
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from datetime import date, datetime, time
from decimal import Decimal
from enum import Enum
from typing import Any
from uuid import UUID

from jsonschema import Draft202012Validator

from .model import ErrorDef, SideEffects, Spec

# --- bindings registry ----------------------------------------------------------

_BINDINGS: dict[str, dict[str, Any]] = {
    "rule": {},
    "state": {},
    "performance": {},
    "authorization": {},
}
_ERROR_CODE: list[Callable[[BaseException], Any]] = []


def _register(kind: str, ref: str, binding: Any) -> Any:
    existing = _BINDINGS[kind].get(ref)
    if existing is not None and _qualname(existing) != _qualname(binding):
        raise ValueError(
            f"two {kind} bindings for {ref}: {_qualname(existing)} and {_qualname(binding)}"
        )
    _BINDINGS[kind][ref] = binding
    return binding


def _qualname(obj: Any) -> str:
    return f"{getattr(obj, '__module__', '?')}.{getattr(obj, '__qualname__', repr(obj))}"


def rule(ref: str) -> Callable[[Any], Any]:
    """Bind a function to a business rule. It receives the row's inputs as keyword arguments."""
    return lambda fn: _register("rule", ref, fn)


def state_machine(ref: str) -> Callable[[Any], Any]:
    """Bind a class (or object) with start/apply/state_of methods to a state machine."""
    return lambda cls: _register("state", ref, cls)


def performance(ref: str) -> Callable[[Any], Any]:
    """Bind a factory returning the zero-argument callable to time for a contract's budget."""
    return lambda fn: _register("performance", ref, fn)


def authorization(ref: str) -> Callable[[Any], Any]:
    """Bind `fn(role)`, which calls the contract as `role` with otherwise valid inputs.

    For each role in security.authz: an allowed call must succeed; a forbidden one must
    raise security.denied_error (or a PermissionError when no denied_error is set).

    If the binding accepts an `effects` argument, it receives an Effects recorder to wire
    into its test doubles, and a refused call must leave it empty. Call `effects.clear()`
    after any setup the binding does before the call.
    """
    return lambda fn: _register("authorization", ref, fn)


def error_code(fn: Callable[[BaseException], Any]) -> Callable[[BaseException], Any]:
    """Register how to read an error code from an exception (default: its `code` attribute)."""
    _ERROR_CODE[:] = [fn]
    return fn


def error_code_of(exc: BaseException) -> Any:
    if _ERROR_CODE:
        return _ERROR_CODE[0](exc)
    return getattr(exc, "code", None)


def bindings() -> dict[str, dict[str, Any]]:
    return _BINDINGS


def clear_bindings() -> None:
    for registry in _BINDINGS.values():
        registry.clear()
    _ERROR_CODE.clear()


def error_matches(error_id: str, error: ErrorDef, code: Any) -> bool:
    return code is not None and code in (error.code, error_id)


def find_error(spec: Spec, code: Any) -> str | None:
    for error_id, error in spec.errors.items():
        if error_matches(error_id, error, code):
            return error_id
    return None


# --- side effects ---------------------------------------------------------------


class Effects:
    """Records a test's side effects so they can be checked against the spec.

    Your test doubles report what they do, e.g. a fake repository calls
    `effects.db("orders", +1)`, a fake event bus calls `effects.event("OrderPlaced")`.
    `verify()` then requires the recording to match the requirement's `side_effects`
    exactly: everything declared happened, as many times as declared, and nothing
    undeclared happened. A requirement test that calls neither `verify()` nor
    `assert_none()` is verified automatically when it ends.
    """

    def __init__(
        self,
        resolver: Callable[[str], tuple[Spec, str]] | None = None,
        default: str | None = None,
    ) -> None:
        self._resolver = resolver
        self._default = default
        self.verified = False
        self.clear()

    def db(self, table: str, change: int | str = 1) -> None:
        self.db_changes.append((table, change))

    def event(self, name: str) -> None:
        self.events.append(name)

    def call(self, service: str, operation: str) -> None:
        self.calls.append((service, operation))

    def cache_set(self, key: str) -> None:
        self.cache_writes.append(key)

    def cache_invalidated(self, key: str) -> None:
        self.cache_invalidations.append(key)

    def clear(self) -> None:
        """Forget everything recorded so far (call it after a test's setup)."""
        self.db_changes: list[tuple[str, int | str]] = []
        self.events: list[str] = []
        self.calls: list[tuple[str, str]] = []
        self.cache_writes: list[str] = []
        self.cache_invalidations: list[str] = []

    def is_empty(self) -> bool:
        return not (
            self.db_changes
            or self.events
            or self.calls
            or self.cache_writes
            or self.cache_invalidations
        )

    def assert_none(self) -> None:
        """Assert that nothing at all was recorded (e.g. at the end of a failure path)."""
        self.verified = True
        problems = compare_side_effects(SideEffects(), self)
        if problems:
            raise AssertionError("expected no side effects:\n  - " + "\n  - ".join(problems))

    def verify(self, requirement: str | None = None) -> None:
        """Check the recording against a requirement's side_effects.

        The requirement defaults to the one the test is marked with.
        """
        self.verified = True
        ref = requirement or self._default
        if ref is None or self._resolver is None:
            raise AssertionError(
                "verify() needs a requirement: mark the test with @pytest.mark.spec('FR-001') "
                "or call verify('FR-001')"
            )
        spec, requirement_id = self._resolver(ref)
        expected = spec.requirements[requirement_id].side_effects
        if expected is None:
            raise AssertionError(
                f"{requirement_id} does not specify side effects. Add side_effects to the spec "
                "(use {} if there must be none)."
            )
        _check(requirement_id, expected, self, "")


AUTO_VERIFIED = "checked after the test, which did not call verify() or assert_none()"


def auto_verify(
    effects: Effects, requirements: Iterable[tuple[str, SideEffects | None]], why: str = ""
) -> None:
    """After a passing requirement test that called neither `verify()` nor `assert_none()`:
    check the recording
    against each of the test's requirements that declares side_effects, in order."""
    if effects.verified:
        return
    for requirement_id, expected in requirements:
        if expected is not None:
            _check(requirement_id, expected, effects, f" ({why or AUTO_VERIFIED})")


def _check(requirement_id: str, expected: SideEffects, effects: Effects, note: str) -> None:
    problems = compare_side_effects(expected, effects)
    if problems:
        raise AssertionError(
            f"side effects do not match {requirement_id}{note}:\n  - " + "\n  - ".join(problems)
        )


def _key_pattern(key: str) -> re.Pattern[str]:
    """'cart:{customer_id}' matches 'cart:42'."""
    parts = re.split(r"\{[^{}]+\}", key)
    return re.compile(".+?".join(re.escape(part) for part in parts))


def compare_side_effects(expected: SideEffects, recorded: Effects) -> list[str]:
    problems: list[str] = []

    by_table: dict[str, list[int | str]] = {}
    for table, change in recorded.db_changes:
        by_table.setdefault(table, []).append(change)
    for table, want in expected.db.items():
        got = by_table.pop(table, None)
        if got is None:
            problems.append(f"expected a change to `{table}` ({want}), none recorded")
        elif isinstance(want, int):
            delta = sum(change for change in got if isinstance(change, int))
            if delta != want:
                problems.append(f"`{table}`: expected {want:+d} rows, recorded {delta:+d}")
    for table, got in by_table.items():
        problems.append(f"undeclared change to `{table}`: {', '.join(map(str, got))}")

    emitted = Counter(recorded.events)
    for event in expected.expected_events():
        got = emitted[event.name]
        if got == 0:
            problems.append(f"expected event `{event.name}`, not emitted")
        elif event.count != "any" and got != event.count:
            problems.append(f"event `{event.name}`: expected {event.count}, emitted {got}")
    declared_events = {event.name for event in expected.expected_events()}
    for name in sorted(set(recorded.events) - declared_events):
        problems.append(f"undeclared event `{name}`")

    made = Counter(recorded.calls)
    declared_calls = {(c.service, c.operation): c.count for c in expected.external_calls}
    for (service, operation), count in sorted(declared_calls.items()):
        got = made[(service, operation)]
        if got == 0:
            problems.append(f"expected external call `{service}.{operation}`, not made")
        elif count != "any" and got != count:
            problems.append(f"external call `{service}.{operation}`: expected {count}, made {got}")
    for service, operation in sorted(set(recorded.calls) - set(declared_calls)):
        problems.append(f"undeclared external call `{service}.{operation}`")

    caches = (
        ("cache write", expected.cache_set, recorded.cache_writes),
        ("cache invalidation", expected.cache_invalidated, recorded.cache_invalidations),
    )
    for label, declared, got_keys in caches:
        patterns = [(_key_pattern(key), key) for key in declared]
        for pattern, key in patterns:
            if not any(pattern.fullmatch(got) for got in got_keys):
                problems.append(f"expected {label} `{key}`, none recorded")
        for got in got_keys:
            if not any(pattern.fullmatch(got) for pattern, _ in patterns):
                problems.append(f"undeclared {label} `{got}`")

    return problems


# --- contracts ------------------------------------------------------------------


def resolve_target(target: str) -> Any:
    """Import 'package.module:Attr.attr'."""
    module_name, _, attr_path = target.partition(":")
    if not module_name or not attr_path:
        raise ValueError(f"target '{target}' must look like 'package.module:attribute'")
    obj: Any = importlib.import_module(module_name)
    for part in attr_path.split("."):
        obj = getattr(obj, part)
    return obj


def to_jsonable(value: Any) -> Any:
    """Turn dataclasses, Pydantic models, UUIDs, datetimes... into JSON-like data."""
    if value is None or isinstance(value, bool | int | float | str):
        return value
    if isinstance(value, Enum):
        return to_jsonable(value.value)
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, datetime | date | time):
        return value.isoformat()
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {f.name: to_jsonable(getattr(value, f.name)) for f in dataclasses.fields(value)}
    if hasattr(value, "model_dump"):
        return to_jsonable(value.model_dump(mode="json"))
    if isinstance(value, Mapping):
        return {str(k): to_jsonable(v) for k, v in value.items()}
    if isinstance(value, list | tuple | set | frozenset):
        return [to_jsonable(v) for v in value]
    return value


def validate_schema(schema: dict[str, Any], instance: Any, what: str) -> None:
    validator = Draft202012Validator(schema, format_checker=Draft202012Validator.FORMAT_CHECKER)
    errors = sorted(validator.iter_errors(instance), key=lambda e: [str(p) for p in e.path])
    if errors:
        lines = [f"{'/'.join(map(str, e.path)) or '<root>'}: {e.message}" for e in errors]
        raise AssertionError(f"{what} violates its schema:\n  - " + "\n  - ".join(lines))


class ContractGuard:
    """Calls a contract's implementation and enforces the contract.

    `guard(payload, **context)` validates `payload` against the input schema, calls
    `fn(**context, **payload)`, validates the result against the output schema, and
    checks that any error raised is one the contract declares. `context` carries
    arguments that are not part of the schema (e.g. the caller's identity).
    """

    def __init__(self, spec: Spec, name: str, fn: Callable[..., Any] | None = None) -> None:
        self.spec = spec
        self.name = name
        self.contract = spec.contracts[name]
        if fn is None:
            if not self.contract.target:
                raise ValueError(f"contract '{name}' has no target; pass the callable explicitly")
            fn = resolve_target(self.contract.target)
        self.fn = fn

    def __call__(self, payload: Mapping[str, Any], /, **context: Any) -> Any:
        validate_schema(self.contract.input, to_jsonable(payload), f"{self.name} input")
        try:
            result = self.fn(**context, **payload)
        except Exception as exc:
            code = error_code_of(exc)
            error_id = find_error(self.spec, code)
            if error_id is None:
                raise AssertionError(
                    f"{self.name} raised {type(exc).__name__}: {exc} (code {code!r}), "
                    "which is not in the spec's error catalog"
                ) from exc
            if error_id not in self.contract.raises:
                raise AssertionError(
                    f"{self.name} raised {error_id} ({code}), which the contract does not "
                    "declare in raises"
                ) from exc
            raise
        if self.contract.output is not None:
            validate_schema(self.contract.output, to_jsonable(result), f"{self.name} output")
        return result

    @contextmanager
    def raises(self, error_id: str) -> Iterator[None]:
        """Assert the block raises the given catalog error."""
        if error_id not in self.spec.errors:
            raise ValueError(f"unknown error {error_id}")
        error = self.spec.errors[error_id]
        try:
            yield
        except Exception as exc:
            if error_matches(error_id, error, error_code_of(exc)):
                return
            raise AssertionError(
                f"expected {error_id} ({error.code}), got {type(exc).__name__}: {exc}"
            ) from exc
        raise AssertionError(f"expected {error_id} ({error.code}), but nothing was raised")
