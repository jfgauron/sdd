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
    def place_order_as(role):            # valid inputs; only the role varies
        return contract("place_order")({"headers": login(role), "body": ...})

`contract("name", ...)` gives what the fixture `sdd_contract` gives. An authorization binding
must use it: sdd checks that a refused call has no side effects. For an interface, it returns
the answer.

Errors are matched to the error catalog by code: by default an exception's `code`
attribute must equal an error's `code` (e.g. "CART_EMPTY") or its ID ("ERR-001").
Register `@error_code` to read codes some other way.
"""

from __future__ import annotations

import dataclasses
import functools
import importlib
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from datetime import date, datetime, time
from decimal import Decimal
from enum import Enum
from pathlib import Path
from typing import Any
from uuid import UUID

from .client import Talk
from .contracts import mode
from .exchange import schema_problems
from .model import ErrorDef, Spec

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

    It uses the contract with `contract(...)`: a refused call must have no side effects.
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


_GUARDS: list[Callable[..., Any]] = []


def contract(ref: str, fn: Callable[..., Any] | None = None, **options: Any) -> Any:
    """The guard of a contract, for bindings: what the fixture `sdd_contract` gives to tests."""
    if not _GUARDS:
        raise RuntimeError("sdd: contract() works only in a pytest run that uses sdd")
    return _GUARDS[-1](ref, fn, **options)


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
    problems = schema_problems(schema, instance)
    if problems:
        raise AssertionError(f"{what} violates its schema:\n  - " + "\n  - ".join(problems))


# Tells the plugin that a test used a contract, and which outcome it saw.
OnUse = Callable[[str, "str | None"], None]


def _kept(method: Callable[..., Any]) -> Callable[..., Any]:
    """Remember the problem that a guard raises: a test that catches it fails all the same."""

    @functools.wraps(method)
    def call(self: Any, *args: Any, **options: Any) -> Any:
        __tracebackhide__ = True
        try:
            return method(self, *args, **options)
        except AssertionError as problem:
            self.talk.broken.append(str(problem))
            raise

    return call


class ContractGuard:
    """Calls a contract's implementation and enforces the contract.

    `guard(payload, **context)` validates `payload` against the input schema, calls
    `fn(**context, **payload)`, validates the result against the output schema, and
    checks that any error raised is one the contract declares. `context` carries
    arguments that are not part of the schema (e.g. the caller's identity).

    Meanwhile `sdd test` sees what leaves the process. `directory` is the one that the code
    works in: its files are compared with the spec by their names in that directory.
    """

    def __init__(
        self,
        spec: Spec,
        name: str,
        fn: Callable[..., Any] | None = None,
        on_use: OnUse = lambda name, outcome: None,
        talk: Talk | None = None,
        directory: str | None = None,
    ) -> None:
        self.spec = spec
        self.name = name
        self.contract = spec.contracts[name]
        self.on_use = on_use
        self.talk = talk or Talk()
        self.directory = directory
        if fn is None:
            if not self.contract.target:
                raise ValueError(f"contract '{name}' has no target; pass the callable explicitly")
            fn = resolve_target(self.contract.target)
        self.fn = fn

    @_kept
    def __call__(self, payload: Mapping[str, Any], /, **context: Any) -> Any:
        validate_schema(self.contract.input, to_jsonable(payload), f"{self.name} input")
        self.on_use(self.name, None)
        try:
            result = self._run(payload, context)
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

    def _run(self, payload: Mapping[str, Any], context: Mapping[str, Any]) -> Any:
        asked = {"contract": f"{self.spec.feature}:{self.name}"}
        self.talk("begin", **asked, options={"directory": self.directory})
        failed = True
        try:
            result = self.fn(**context, **payload)
            failed = False
            return result
        finally:
            self.talk("end", **asked, failed=failed)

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


class Answer:
    """What an interface answered. Check it: `answer.expect(201)` or `answer.expect("ERR-002")`.

    `outcome` is an exit code, a status... `error` is the catalog error, if any. What came back
    is in `observation`, and each part is an attribute: `.stdout`, `.body`, `.response`...
    """

    def __init__(self, spec: Spec, name: str, told: Mapping[str, Any], talk: Talk) -> None:
        self.contract = name
        self.outcome: str = told["outcome"]
        self.error: str | None = told["error"]
        self.observation: dict[str, Any] = told["observation"]
        self._errors = spec.errors
        self.talk = talk
        talk.unchecked.append(name)
        self._checked = False

    @_kept
    def expect(self, wanted: int | str) -> Answer:
        """Require an outcome (409, "NOT_FOUND") or an error of the catalog ("ERR-002")."""
        __tracebackhide__ = True
        if not self._checked:
            self._checked = True
            self.talk.unchecked.remove(self.contract)
        got = self.error if wanted in self._errors else self.outcome
        if str(wanted) != str(got):
            seen = f"outcome {self.outcome}" + (f" ({self.error})" if self.error else "")
            raise AssertionError(
                f"`{self.contract}`: expected {wanted}, got {seen}: {self.observation}"
            )
        return self

    def __getattr__(self, name: str) -> Any:
        try:
            return self.__dict__["observation"][name]
        except KeyError:
            raise AttributeError(name) from None

    def __repr__(self) -> str:
        return f"<{self.contract}: {self.outcome} {self.error or ''} {self.observation}>"


class InterfaceGuard:
    """Uses an interface the way its user does, and enforces its contract.

    `guard(input)` runs the program, sends the request, or reads the written file, and returns
    the `Answer`. An outcome the contract does not declare, or one that is not as declared,
    fails the test. Check each answer with `expect`:

        sdd_contract("place_order")({"body": {"item": "lamp"}}).expect(201)

    For what the feature reads (a consumed event, a read file), pass the code that takes it in:
    it is called with the file's path, or with the payload (and the headers, when the contract
    has them). Its error is the outcome `rejected`; otherwise the outcome is `accepted`.
    """

    def __init__(
        self,
        spec: Spec,
        name: str,
        fn: Callable[..., Any] | None = None,
        options: Mapping[str, Any] | None = None,
        on_use: OnUse = lambda name, outcome: None,
        talk: Talk | None = None,
    ) -> None:
        self.spec = spec
        self.name = name
        self.contract = spec.contracts[name]
        self.options = _options(options or {})
        self.talk = talk or Talk()
        self.on_use = on_use
        self.fn = fn
        delivers = mode(self.contract) == "deliver"
        if delivers and fn is None:
            raise ValueError(f"contract '{name}': pass the code that reads the {self.kind}")
        if not delivers and fn is not None:
            raise ValueError(
                f"contract '{name}' is a {self.kind} interface: "
                "sdd uses the real one, not a callable"
            )

    @property
    def kind(self) -> str:
        return self.contract.kind

    @_kept
    def __call__(self, given: Mapping[str, Any] | None = None, /, **options: Any) -> Answer:
        """Use the interface once. `options` replace those of the guard for this use."""
        __tracebackhide__ = True
        asked = {
            "contract": f"{self.spec.feature}:{self.name}",
            "options": {**self.options, **_options(options)},
        }
        payload = to_jsonable(given or {})
        if self.fn is None:
            told = self.talk("exchange", **asked, input=payload)
        else:
            told = self._deliver(asked, payload)
        self.on_use(self.name, told["outcome"])
        return Answer(self.spec, self.name, told, self.talk)

    def _deliver(self, asked: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
        assert self.fn is not None
        prepared = self.talk("prepare", **asked, input=payload)
        delivered = prepared["given"]
        if self.kind == "file":
            arguments = [Path(delivered["path"])]
        else:
            arguments = [delivered.get("payload")]
            if self.contract.headers:
                arguments.append(delivered.get("headers", {}))
        result: dict[str, Any] = {"refused": prepared["refused"]}
        try:
            self.fn(*arguments)
        except Exception as exc:
            result["error"] = to_jsonable(error_code_of(exc))
            result["message"] = f"{type(exc).__name__}: {exc}"
            try:
                return self.talk("judge", **asked, **result)
            except AssertionError as problem:
                raise problem from exc
        return self.talk("judge", **asked, **result)


OPTIONS = ("base_url", "directory", "environment", "timeout")


def _options(given: Mapping[str, Any]) -> dict[str, Any]:
    for name in given:
        if name not in OPTIONS:
            raise TypeError(f"unknown option {name} (there are {', '.join(OPTIONS)})")
    found = dict(given)
    if found.get("directory") is not None:
        found["directory"] = str(Path(found["directory"]).absolute())
    if "environment" in found:
        found["environment"] = {
            k: v if v is None else str(v) for k, v in (found["environment"] or {}).items()
        }
    return found


class ServiceGuard:
    """A service of wiring.yaml, for the test itself. What a test does there is its setup."""

    def __init__(self, name: str, talk: Talk) -> None:
        self.name, self.talk = name, talk

    @property
    def address(self) -> str:
        return self.talk("service", service=self.name)["address"]

    def answer(self, operation: str, *answers: Mapping[str, Any]) -> None:
        """What a fake answers in this test: `answer("charge", {"status": 402})`.

        With several, each request gets the next one; the last one is for all that follow.
        """
        self.talk("service", service=self.name, operation=operation, answers=to_jsonable(answers))

    def received(self) -> list[dict[str, Any]]:
        """What arrived in this test. A call has `operation`, `request` and `body`; an event
        has `event` and `body`."""
        return self.talk("service", service=self.name, received=True)["received"]


def guard(
    spec: Spec,
    name: str,
    fn: Callable[..., Any] | None = None,
    *,
    on_use: OnUse = lambda name, outcome: None,
    talk: Talk | None = None,
    **options: Any,
) -> ContractGuard | InterfaceGuard:
    """The guard for a contract, whatever its kind."""
    if mode(spec.contracts[name]) == "call":
        directory = _options(options).pop("directory", None)
        if set(options) - {"directory"}:
            raise TypeError(f"contract '{name}' is a function: its only option is directory")
        return ContractGuard(spec, name, fn, on_use, talk, directory)
    return InterfaceGuard(spec, name, fn, options, on_use, talk)
