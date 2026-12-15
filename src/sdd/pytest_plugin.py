"""pytest plugin: tests generated from specs, traceability, and spec coverage.

Configure it in pytest.ini / pyproject.toml:

    sdd_specs = spec            # spec files or directories (required to activate)
    sdd_strict = true           # fail the run when a spec item has no passing test
    sdd_perf_runs = 30          # timed runs per performance budget

What it does:

- generates tests: each decision-table row, every (from, to) pair of each state
  machine, contract schemas and targets, and performance budgets;
- links hand-written tests to spec items with @pytest.mark.spec("FR-001") and
  rejects markers that name unknown items;
- provides the `sdd_effects` and `sdd_contract` fixtures, and checks the side effects
  of a requirement test that did not call `sdd_effects.verify()` when it ends;
- prints a coverage report and, in strict mode, fails when an item is not covered.
"""

from __future__ import annotations

import inspect
import math
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

from . import testing
from .index import CoverageKey, Ref, SpecIndex
from .loader import SpecError, discover, load_spec
from .model import SideEffects, Spec

PLUGIN_NAME = "sdd-plugin"
_RANK = {"passed": 0, "skipped": 1, "failed": 2}


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addini("sdd_specs", type="paths", default=[], help="Spec files or directories.")
    parser.addini(
        "sdd_strict", type="bool", default=False, help="Fail if a spec item is not covered."
    )
    parser.addini("sdd_perf_runs", default="30", help="Timed runs per performance budget.")
    group = parser.getgroup("sdd", "spec-driven development")
    group.addoption(
        "--sdd-strict",
        action="store_true",
        default=False,
        help="Fail if a spec item has no passing test.",
    )


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "spec(*ids): the spec items this test verifies.")
    config.addinivalue_line("markers", "sdd: a test generated from a spec.")
    paths = config.getini("sdd_specs")
    if not paths:
        return
    try:
        files = discover(paths)
        index = SpecIndex([(path, load_spec(path)) for path in files])
    except SpecError as exc:
        raise pytest.UsageError(f"sdd: {exc}") from exc
    if not files:
        raise pytest.UsageError(f"sdd: no *.spec.yaml files found in {', '.join(map(str, paths))}")
    config.pluginmanager.register(SddPlugin(config, index), PLUGIN_NAME)


def pytest_unconfigure(config: pytest.Config) -> None:
    testing.clear_bindings()


def _plugin(config: pytest.Config) -> SddPlugin:
    plugin = config.pluginmanager.get_plugin(PLUGIN_NAME)
    if plugin is None:
        raise pytest.UsageError("sdd: set `sdd_specs` in your pytest configuration")
    return plugin


# --- fixtures -------------------------------------------------------------------


@pytest.fixture
def sdd_effects(request: pytest.FixtureRequest) -> testing.Effects:
    """Side-effect recorder; `verify()` checks it against the marked requirement."""
    plugin = _plugin(request.config)
    requirements = [
        ref
        for ref in getattr(request.node, "sdd_refs", [])
        if ref.id in plugin.index.specs[ref.feature].requirements
    ]
    default = str(requirements[0]) if len(requirements) == 1 else None
    return testing.Effects(resolver=plugin.resolve_requirement, default=default)


@pytest.fixture
def sdd_contract(
    request: pytest.FixtureRequest,
) -> Callable[..., testing.ContractGuard]:
    """`sdd_contract("place_order", fn=None)` returns a guard that enforces the contract."""
    plugin = _plugin(request.config)

    def make(name: str, fn: Callable[..., Any] | None = None) -> testing.ContractGuard:
        ref = plugin.index.resolve_kind(name, "contracts")
        return testing.ContractGuard(plugin.index.specs[ref.feature], ref.id, fn)

    return make


# --- the plugin -----------------------------------------------------------------


class SddPlugin:
    def __init__(self, config: pytest.Config, index: SpecIndex) -> None:
        self.config = config
        self.index = index
        self.strict = bool(config.getoption("sdd_strict") or config.getini("sdd_strict"))
        self.perf_runs = int(config.getini("sdd_perf_runs"))
        self.covers: dict[str, list[CoverageKey]] = {}
        self.outcomes: dict[str, str] = {}
        self.skip_reasons: dict[str, str] = {}
        self.deselected = 0
        self.bound: dict[tuple[str, Ref], Any] = {}
        self.strict_failure = False

    def resolve_requirement(self, ref: str) -> tuple[Spec, str]:
        resolved = self.index.resolve_kind(ref, "requirements")
        return self.index.specs[resolved.feature], resolved.id

    def binding(self, kind: str, ref: Ref) -> Any:
        return self.bound.get((kind, ref))

    # collection

    @pytest.hookimpl(tryfirst=True)
    def pytest_collection_modifyitems(
        self, session: pytest.Session, config: pytest.Config, items: list[pytest.Item]
    ) -> None:
        problems: list[str] = []
        sections = {
            "rule": "rules",
            "state": "states",
            "performance": "performance",
            "authorization": "contracts",
        }
        for kind, registry in testing.bindings().items():
            for ref, binding in registry.items():
                try:
                    self.bound[(kind, self.index.resolve_kind(ref, sections[kind]))] = binding
                except LookupError as exc:
                    problems.append(f"@{_decorator(kind)}({ref!r}): {exc}")

        for feature, path in self.index.paths.items():
            spec_file = SpecFile.from_parent(session, path=path.resolve())
            spec_file.feature = feature
            items.extend(spec_file.collect())

        for item in items:
            refs: list[Ref] = []
            for mark in item.iter_markers("spec"):
                for ref in mark.args:
                    try:
                        refs.append(self.index.resolve(ref))
                    except LookupError as exc:
                        problems.append(f"{item.nodeid}: {exc}")
            item.sdd_refs = refs  # type: ignore[attr-defined]
            keys = [self.index.coverage_key(ref) for ref in refs]
            keys += getattr(item, "sdd_covers", [])
            self.covers[item.nodeid] = [key for key in keys if key is not None]

        if problems:
            raise pytest.UsageError("sdd: invalid spec references:\n  " + "\n  ".join(problems))

    def pytest_deselected(self, items: list[pytest.Item]) -> None:
        self.deselected += len(items)

    @pytest.hookimpl(wrapper=True)
    def pytest_runtest_call(self, item: pytest.Item) -> Iterator[None]:
        result = yield  # raises if the test failed: then there is nothing more to check
        requirements = [
            (ref.id, self.index.specs[ref.feature].requirements[ref.id].side_effects)
            for ref in getattr(item, "sdd_refs", [])
            if ref.id in self.index.specs[ref.feature].requirements
        ]
        if any(expected is not None for _, expected in requirements):
            effects = getattr(item, "funcargs", {}).get("sdd_effects")
            if effects is None:
                testing.auto_verify(
                    testing.Effects(),
                    requirements,
                    "checked after the test, which did not use the sdd_effects fixture",
                )
            else:
                testing.auto_verify(effects, requirements)
        return result

    # results

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        if report.nodeid not in self.covers:
            return
        if report.failed:
            outcome = "failed"
        elif report.skipped:
            outcome = "skipped"
            if isinstance(report.longrepr, tuple):
                self.skip_reasons[report.nodeid] = str(report.longrepr[2]).removeprefix("Skipped: ")
        elif report.when == "call":
            outcome = "passed"
        else:
            return
        previous = self.outcomes.get(report.nodeid, "passed")
        self.outcomes[report.nodeid] = max(previous, outcome, key=_RANK.__getitem__)

    def coverage(self) -> dict[CoverageKey, tuple[str, str]]:
        """Status per spec item: (passed | failed | skipped | missing, detail)."""
        outcomes: dict[CoverageKey, list[str]] = {key: [] for key in self.index.coverage_keys()}
        reasons: dict[CoverageKey, str] = {}
        for nodeid, keys in self.covers.items():
            outcome = self.outcomes.get(nodeid)
            if outcome is None:
                continue
            for key in keys:
                outcomes.setdefault(key, []).append(outcome)
                if nodeid in self.skip_reasons:
                    reasons[key] = self.skip_reasons[nodeid]
        result = {}
        for key, results in outcomes.items():
            if "failed" in results:
                result[key] = ("failed", f"{results.count('failed')} failing test(s)")
            elif "passed" in results:
                result[key] = ("passed", f"{len(results)} test(s)")
            elif results:
                result[key] = ("skipped", reasons.get(key, "all tests skipped"))
            else:
                result[key] = ("missing", _missing_hint(key))
        return result

    def pytest_sessionfinish(self, session: pytest.Session, exitstatus: int) -> None:
        if not self.strict or self.deselected or exitstatus != 0:
            return
        if any(status != "passed" for status, _ in self.coverage().values()):
            self.strict_failure = True
            session.exitstatus = pytest.ExitCode.TESTS_FAILED

    def pytest_terminal_summary(self, terminalreporter: Any) -> None:
        tr = terminalreporter
        coverage = self.coverage()
        tr.section("sdd spec coverage")
        for feature in self.index.specs:
            keys = [key for key in coverage if key[0] == feature]
            covered = sum(coverage[key][0] == "passed" for key in keys)
            tr.write_line(f"{feature}: {covered}/{len(keys)} spec items covered")
            for key in keys:
                status, detail = coverage[key]
                if status != "passed" or tr.verbosity > 0:
                    tr.write_line(f"  {status:<8} {self.index.label(key)}  ({detail})")
        if self.strict_failure:
            tr.write_line("sdd_strict: some spec items are not covered by a passing test", red=True)
        elif self.strict and self.deselected:
            tr.write_line("sdd_strict not enforced: some tests were deselected", yellow=True)


def _decorator(kind: str) -> str:
    return {
        "rule": "rule",
        "state": "state_machine",
        "performance": "performance",
        "authorization": "authorization",
    }[kind]


def _missing_hint(key: CoverageKey) -> str:
    feature, kind, name = key
    if kind == "requirement":
        return f"no test marked @pytest.mark.spec({name!r})"
    return f"no binding: @sdd.testing.{_decorator(kind)}({name!r})"


# --- generated tests ------------------------------------------------------------


class SpecFile(pytest.File):
    feature: str

    def collect(self) -> Iterator[SpecItem]:
        plugin = _plugin(self.config)
        spec = plugin.index.specs[self.feature]
        feature = self.feature

        for name, contract in spec.contracts.items():
            yield SpecItem.from_parent(
                self,
                name=f"{name}[schema]",
                check=lambda c=contract: check_contract_schemas(c.input, c.output),
                covers=[],
            )
            if contract.kind == "function" and contract.target:
                yield SpecItem.from_parent(
                    self,
                    name=f"{name}[target]",
                    check=lambda t=contract.target: check_contract_target(t),
                    covers=[],
                )

        for rule_id, rule in spec.rules.items():
            ref = Ref(feature, rule_id)
            for row in range(1, len(rule.decision_table) + 1):
                yield SpecItem.from_parent(
                    self,
                    name=f"{rule_id}[{row}]",
                    check=lambda r=ref, i=row: check_rule_row(
                        spec, r.id, i, _require(plugin, "rule", r)
                    ),
                    covers=[(feature, "rule", rule_id)],
                )

        for name, machine in spec.states.items():
            ref = Ref(feature, name)
            for source in machine.transitions:
                yield SpecItem.from_parent(
                    self,
                    name=f"{name}[{source}]",
                    check=lambda r=ref, s=source: check_state_machine(
                        spec, r.id, s, _require(plugin, "state", r)
                    ),
                    covers=[(feature, "state", name)],
                )

        for name in spec.performance:
            ref = Ref(feature, name)
            yield SpecItem.from_parent(
                self,
                name=f"{name}[performance]",
                check=lambda r=ref: check_performance(
                    spec, r.id, _require(plugin, "performance", r), plugin.perf_runs
                ),
                covers=[(feature, "performance", name)],
            )

        if spec.security.authz:
            for name in spec.contracts:
                ref = Ref(feature, name)
                for role in spec.security.authz:
                    yield SpecItem.from_parent(
                        self,
                        name=f"{name}[as-{role}]",
                        check=lambda r=ref, ro=role: check_authorization(
                            spec, r.id, ro, _require(plugin, "authorization", r)
                        ),
                        covers=[(feature, "authorization", name)],
                    )


class SpecItem(pytest.Item):
    def __init__(
        self, *, check: Callable[[], None], covers: list[CoverageKey], **kwargs: Any
    ) -> None:
        super().__init__(**kwargs)
        self.check = check
        self.sdd_covers = covers
        self.add_marker("sdd")

    def runtest(self) -> None:
        self.check()

    def reportinfo(self) -> tuple[Path, int | None, str]:
        return self.path, None, self.name


def _require(plugin: SddPlugin, kind: str, ref: Ref) -> Any:
    binding = plugin.binding(kind, ref)
    if binding is None:
        pytest.skip(f"no binding: register one with @sdd.testing.{_decorator(kind)}('{ref.id}')")
    return binding


def _fail(message: str) -> None:
    pytest.fail(message, pytrace=False)


def check_contract_schemas(*schemas: dict[str, Any] | None) -> None:
    for label, schema in zip(("input", "output"), schemas, strict=True):
        if schema is None:
            continue
        try:
            Draft202012Validator.check_schema(schema)
        except SchemaError as exc:
            where = "/".join(map(str, exc.path)) or "<root>"
            _fail(f"{label} schema is not valid JSON Schema at {where}: {exc.message}")


def check_contract_target(target: str) -> None:
    try:
        obj = testing.resolve_target(target)
    except (ImportError, AttributeError, ValueError) as exc:
        _fail(f"target '{target}' cannot be resolved: {exc}")
        return
    if not callable(obj):
        _fail(f"target '{target}' is not callable")


def check_rule_row(spec: Spec, rule_id: str, row_number: int, binding: Any) -> None:
    rule = spec.rules[rule_id]
    row = rule.decision_table[row_number - 1]
    inputs = {name: row[name] for name in rule.inputs}
    case = f"{rule_id} row {row_number} ({', '.join(f'{k}={v!r}' for k, v in inputs.items())})"
    expected_error = row.get("error")
    try:
        result = binding(**inputs)
    except Exception as exc:
        code = testing.error_code_of(exc)
        if expected_error is None:
            raise AssertionError(f"{case}: raised {type(exc).__name__}: {exc}") from exc
        error = spec.errors[str(expected_error)]
        if not testing.error_matches(str(expected_error), error, code):
            raise AssertionError(
                f"{case}: expected {expected_error} ({error.code}), got error code {code!r}"
            ) from exc
        return
    if expected_error is not None:
        _fail(f"{case}: expected {expected_error}, but it returned {result!r}")
    if not isinstance(result, dict):
        _fail(f"{case}: the binding must return a dict of outputs, got {result!r}")
    missing = object()
    mismatches = [
        f"{name}: expected {want!r}, got {'nothing' if got is missing else repr(got)}"
        for name in rule.outputs
        if name in row
        for want, got in [(row[name], result.get(name, missing))]
        if got != want
    ]
    if mismatches:
        _fail(f"{case}:\n  " + "\n  ".join(mismatches))


def check_state_machine(spec: Spec, name: str, source: str, binding: Any) -> None:
    machine_spec = spec.states[name]
    machine = binding() if isinstance(binding, type) else binding
    problems: list[str] = []
    entity = machine.start(source)
    if machine.state_of(entity) != source:
        _fail(f"start({source!r}) returned an entity in state {machine.state_of(entity)!r}")
    for target in machine_spec.transitions:
        entity = machine.start(source)
        allowed = target in machine_spec.transitions[source]
        try:
            machine.apply(entity, target)
        except Exception as exc:
            if allowed:
                problems.append(f"{source} -> {target} is allowed but raised {exc!r}")
            elif (state := machine.state_of(entity)) != source:
                problems.append(f"{source} -> {target} was refused but the state became {state!r}")
            continue
        if not allowed:
            problems.append(f"{source} -> {target} is forbidden but was accepted")
        elif (state := machine.state_of(entity)) != target:
            problems.append(f"{source} -> {target} succeeded but the state is {state!r}")
    if problems:
        _fail(f"state machine `{name}` from `{source}`:\n  - " + "\n  - ".join(problems))


def check_performance(spec: Spec, name: str, factory: Any, runs: int) -> None:
    budget = spec.performance[name]
    limits = [("p50", 50, budget.p50_ms), ("p95", 95, budget.p95_ms), ("p99", 99, budget.p99_ms)]
    if all(limit is None for _, _, limit in limits):
        pytest.skip("throughput budgets need a load test; only latency is checked here")
    fn = factory()
    for _ in range(min(3, runs)):
        fn()
    samples = []
    for _ in range(runs):
        start = time.perf_counter()
        fn()
        samples.append((time.perf_counter() - start) * 1000)
    samples.sort()

    def percentile(p: int) -> float:
        return samples[max(0, math.ceil(p / 100 * len(samples)) - 1)]

    problems = [
        f"{label} {percentile(p):.2f} ms exceeds the budget of {limit:g} ms"
        for label, p, limit in limits
        if limit is not None and percentile(p) > limit
    ]
    if problems:
        _fail(f"`{name}` over {runs} runs:\n  - " + "\n  - ".join(problems))


def check_authorization(spec: Spec, contract: str, role: str, binding: Any) -> None:
    allowed = contract in spec.security.authz[role]
    denied_id = spec.security.denied_error
    denial = f"{denied_id} ({spec.errors[denied_id].code})" if denied_id else "a PermissionError"

    def is_denial(exc: Exception) -> bool:
        if denied_id:
            code = testing.error_code_of(exc)
            return testing.error_matches(denied_id, spec.errors[denied_id], code)
        return isinstance(exc, PermissionError)

    effects = testing.Effects()
    try:
        if _accepts_effects(binding):
            binding(role, effects=effects)
        else:
            binding(role)
    except Exception as exc:
        if not is_denial(exc):
            raise AssertionError(
                f"calling `{contract}` as `{role}` raised {exc!r}, which is not a denial "
                f"(expected {denial} or success)"
            ) from exc
        if allowed:
            _fail(f"role `{role}` may call `{contract}`, but was denied")
        problems = testing.compare_side_effects(SideEffects(), effects)
        if problems:
            _fail(
                f"role `{role}` was refused `{contract}`, but the refused call had side effects:"
                "\n  - " + "\n  - ".join(problems)
            )
        return
    if not allowed:
        _fail(
            f"role `{role}` may not call `{contract}`, but the call succeeded (expected {denial})"
        )


def _accepts_effects(binding: Any) -> bool:
    try:
        parameters = inspect.signature(binding).parameters.values()
    except (TypeError, ValueError):
        return False
    return any(p.name == "effects" or p.kind is inspect.Parameter.VAR_KEYWORD for p in parameters)
