"""pytest plugin: tests generated from specs, traceability, and spec coverage.

Configure it in pytest.ini / pyproject.toml:

    sdd_specs = spec            # spec files or directories (required to activate)
    sdd_strict = true           # fail the run when a spec item has no passing test
    sdd_perf_runs = 30          # timed runs per performance budget

What it does:

- runs the tests under observation, as `sdd test` does, when nobody observes them yet;
- generates tests: each decision-table row, every (from, to) pair of each state
  machine, contract schemas and targets, and performance budgets;
- links hand-written tests to spec items with @pytest.mark.spec("FR-001") and
  rejects markers that name unknown items;
- provides the `sdd_contract` and `sdd_service` fixtures;
- when a test ends, compares what `sdd test` saw with the side effects that its requirements
  declare, and requires that each answer of an interface was checked with `expect`;
- counts a requirement as covered only when a passing test used its contract, and every
  outcome of an interface only when a passing test saw it;
- prints a coverage report and, in strict mode, fails when an item is not covered.
"""

from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

from . import testing
from .client import Talk, not_seen
from .index import CoverageKey, Ref, SpecIndex
from .loader import SpecError, discover, load_spec
from .model import Spec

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
    group.addoption(
        "--sdd-unseen",
        action="store_true",
        default=False,
        help="Do not look at side effects, and start no services of wiring.yaml. "
        "Requirements with side effects are then unproven.",
    )


# --- run under observation ------------------------------------------------------

_ONLY_SHOWS = (
    "help",
    "version",
    "collectonly",
    "markers",
    "showfixtures",
    "show_fixtures_per_test",
)

# Runs pytest with the import path and the name of the first process.
_AGAIN = (
    "import json, sys; sys.path[:], sys.argv[0] = json.loads(sys.argv.pop(1)); "
    "import pytest; sys.exit(pytest.main())"
)


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_load_initial_conftests(early_config: pytest.Config) -> Iterator[None]:
    """Run the same tests in a process that sdd observes from its start, and end with its result.

    This comes before the output is captured and before any code of the project is imported.
    """
    if _must_observe(early_config):
        from .session import run
        from .wiring import WiringError, find_wiring

        try:
            wiring = find_wiring(early_config.rootpath)
        except WiringError as exc:
            raise pytest.UsageError(f"sdd: {exc}") from exc
        sys.stdout.flush()
        raise SystemExit(run(_again(early_config), wiring))
    return (yield)


def _must_observe(config: pytest.Config) -> bool:
    if not config.getini("sdd_specs") or os.environ.get("SDD_SESSION"):
        return False
    options = config.known_args_namespace
    if options.sdd_unseen:
        # In the environment, so that the processes of pytest-xdist know it as well.
        os.environ["SDD_UNSEEN"] = "the tests ran with --sdd-unseen: nobody saw what they did"
    if os.environ.get("SDD_UNSEEN") or any(getattr(options, o, False) for o in _ONLY_SHOWS):
        return False
    # A program gave its own objects to pytest.main(): they cannot go to another process.
    return not config.invocation_params.plugins


def _again(config: pytest.Config) -> list[str]:
    flags = subprocess._args_from_interpreter_flags()  # type: ignore[attr-defined]
    same = json.dumps([sys.path, sys.argv[0]])
    arguments = [os.fspath(a) for a in config.invocation_params.args]
    return [sys.executable, *flags, "-c", _AGAIN, same, *arguments]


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
    plugin = SddPlugin(config, index)
    config.pluginmanager.register(plugin, PLUGIN_NAME)
    testing._GUARDS.append(plugin.guard)


def pytest_unconfigure(config: pytest.Config) -> None:
    testing.clear_bindings()
    if config.pluginmanager.has_plugin(PLUGIN_NAME):
        testing._GUARDS.pop()


def _plugin(config: pytest.Config) -> SddPlugin:
    plugin = config.pluginmanager.get_plugin(PLUGIN_NAME)
    if plugin is None:
        raise pytest.UsageError("sdd: set `sdd_specs` in your pytest configuration")
    return plugin


# --- fixtures -------------------------------------------------------------------


@pytest.fixture
def sdd_service(request: pytest.FixtureRequest) -> Callable[[str], testing.ServiceGuard]:
    """`sdd_service("billing")`: a service of wiring.yaml.

    `.address` lets the test prepare or read it; `.answer("charge", {"status": 402})` says
    what a fake answers in this test; `.received()` gives what arrived.
    """
    plugin = _plugin(request.config)
    return lambda name: testing.ServiceGuard(name, plugin.talk)


@pytest.fixture
def sdd_contract(
    request: pytest.FixtureRequest,
) -> Callable[..., Any]:
    """`sdd_contract("place_order", fn)` returns a guard that enforces the contract.

    A function contract gives a `ContractGuard`, which calls `fn`. Any other kind gives an
    `InterfaceGuard`, which uses the real interface. Its options are `directory=`,
    `environment=`, `timeout=`, and `base_url=` for a server that sdd does not start.
    """
    return _plugin(request.config).guard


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
        self.running: str | None = None
        self.talk = Talk()  # that of the running test
        self.proven: dict[str, set[str]] = {}  # test -> requirements, as feature:FR-001
        self.unproven: dict[str, dict[str, str]] = {}  # test -> requirement -> why
        # test -> the (feature, contract, outcome) it used; outcome is None for a function
        self.uses: dict[str, set[tuple[str, str, str | None]]] = {}

    def guard(self, ref: str, fn: Callable[..., Any] | None = None, **options: Any) -> Any:
        found = self.index.resolve_kind(ref, "contracts")
        uses = self.uses.setdefault(self.running or "", set())
        return testing.guard(
            self.index.specs[found.feature],
            found.id,
            fn,
            on_use=lambda name, outcome: uses.add((found.feature, name, outcome)),
            talk=self.talk,
            **options,
        )

    @pytest.hookimpl(wrapper=True)
    def pytest_runtest_protocol(self, item: pytest.Item) -> Iterator[None]:
        self.running = item.nodeid
        self.talk = Talk(
            item.nodeid,
            [str(path) for path in self.index.paths.values()],
            [f"{r.feature}:{r.id}" for r in self._requirements(item)],
        )
        try:
            return (yield)
        finally:
            self.talk.finish()  # after a failure, or what the teardown of fixtures did
            self.running = None

    def _requirements(self, item: pytest.Item) -> list[Ref]:
        return [
            ref
            for ref in getattr(item, "sdd_refs", [])
            if ref.id in self.index.specs[ref.feature].requirements
        ]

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
        found = self.talk.finish()
        self.proven[item.nodeid] = set(found["proven"])
        self.unproven[item.nodeid] = found["unproven"]
        problems = list(found["problems"])
        problems += [problem for problem in self.talk.broken if problem not in problems]
        if self._requirements(item):
            problems += [
                f"`{name}` was used, but its outcome was never checked: add .expect(...)"
                for name in dict.fromkeys(self.talk.unchecked)
            ]
        if problems:
            raise AssertionError("\n".join(problems))
        return result

    # results: they travel in the report, because the test may run in a worker of pytest-xdist

    @pytest.hookimpl(wrapper=True)
    def pytest_runtest_makereport(self, item: pytest.Item) -> Iterator[None]:
        report = yield
        name = item.nodeid
        report.sdd_found = {
            "covers": [list(key) for key in self.covers.get(name, ())],
            "proven": sorted(self.proven.get(name, ())),
            "unproven": self.unproven.get(name, {}),
            "uses": [list(use) for use in self.uses.get(name, ())],
        }
        return report

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        found = getattr(report, "sdd_found", None)
        if found is None:
            return
        self.covers[report.nodeid] = [tuple(key) for key in found["covers"]]
        self.proven[report.nodeid] = set(found["proven"])
        self.unproven[report.nodeid] = found["unproven"]
        # a guard that a fixture made still adds to the same set
        self.uses.setdefault(report.nodeid, set()).update(tuple(use) for use in found["uses"])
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
        passed = [nodeid for nodeid, outcome in self.outcomes.items() if outcome == "passed"]
        for nodeid in passed:
            for feature, contract, seen in self.uses.get(nodeid, ()):
                if seen is not None:
                    outcomes[(feature, "outcome", f"{contract}.{seen}")].append("passed")
        result = {}
        for key, results in outcomes.items():
            if "failed" in results:
                result[key] = ("failed", f"{results.count('failed')} failing test(s)")
            elif "passed" in results and (unused := self._unused_contract(key, passed)):
                result[key] = ("unproven", f"no passing test of it used `{unused}` through sdd")
            elif "passed" in results and (why := self._why_unproven(key, passed)):
                result[key] = ("unproven", why)
            elif "passed" in results:
                result[key] = ("passed", f"{len(results)} test(s)")
            elif results:
                result[key] = ("skipped", reasons.get(key, "all tests skipped"))
            else:
                result[key] = ("missing", _missing_hint(key))
        return result

    def _unused_contract(self, key: CoverageKey, passed: list[str]) -> str | None:
        """The contract of a requirement, when none of its passing tests used it."""
        feature, kind, name = key
        if kind != "requirement":
            return None
        contract = self.index.specs[feature].requirements[name].contract
        if contract is None:
            return None
        for nodeid in passed:
            if key in self.covers[nodeid] and any(
                (used_in, used) == (feature, contract)
                for used_in, used, _ in self.uses.get(nodeid, ())
            ):
                return None
        return contract

    def _why_unproven(self, key: CoverageKey, passed: list[str]) -> str | None:
        """Why nobody knows that the declared side effects are the real ones."""
        feature, kind, name = key
        if (
            kind != "requirement"
            or self.index.specs[feature].requirements[name].side_effects is None
        ):
            return None
        ref = f"{feature}:{name}"
        tests = [nodeid for nodeid in passed if key in self.covers[nodeid]]
        if any(ref in self.proven.get(nodeid, ()) for nodeid in tests):
            return None
        told = [self.unproven.get(nodeid, {}).get(ref) for nodeid in tests]
        return "its side effects are not proven: " + (
            not_seen() or next(filter(None, told), "no passing test of it used a contract")
        )

    @pytest.hookimpl(optionalhook=True)
    def pytest_testnodedown(self, node: Any, error: object) -> None:
        """A worker of pytest-xdist ended. All workers collect, and deselect, the same tests."""
        self.deselected = max(self.deselected, getattr(node, "workeroutput", {}).get("sdd", 0))

    def pytest_sessionfinish(self, session: pytest.Session, exitstatus: int) -> None:
        if hasattr(self.config, "workeroutput"):
            self.config.workeroutput["sdd"] = self.deselected
            return  # a worker knows only a part of the results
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
    if kind == "outcome":
        return "no passing test saw it"
    return f"no binding: @sdd.testing.{_decorator(kind)}({name!r})"


# --- generated tests ------------------------------------------------------------


class SpecFile(pytest.File):
    feature: str

    def collect(self) -> Iterator[SpecItem]:
        plugin = _plugin(self.config)
        spec = plugin.index.specs[self.feature]
        feature = self.feature

        for name, contract in spec.contracts.items():
            if contract.kind != "function":
                continue  # loading the spec checked it, and its outcomes need real tests
            yield SpecItem.from_parent(
                self,
                name=f"{name}[schema]",
                check=lambda c=contract: check_contract_schemas(c.input, c.output),
                covers=[],
            )
            if contract.target:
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

        for name in spec.role_contracts():
            ref = Ref(feature, name)
            for role in spec.security.authz:
                yield SpecItem.from_parent(
                    self,
                    name=f"{name}[as-{role}]",
                    check=lambda r=ref, ro=role: check_authorization(
                        spec, r.id, ro, _require(plugin, "authorization", r), plugin.talk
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


class _Denied(Exception):
    """An interface answered with the error that refuses a role."""

    def __init__(self, error_id: str) -> None:
        super().__init__(f"it answered with {error_id}")
        self.code = error_id


def check_authorization(spec: Spec, contract: str, role: str, binding: Any, talk: Talk) -> None:
    allowed = contract in spec.security.authz[role]
    denied_id = spec.security.denied_error
    denial = f"{denied_id} ({spec.errors[denied_id].code})" if denied_id else "a PermissionError"

    def is_denial(exc: Exception) -> bool:
        if denied_id:
            code = exc.code if isinstance(exc, _Denied) else testing.error_code_of(exc)
            return testing.error_matches(denied_id, spec.errors[denied_id], code)
        return isinstance(exc, PermissionError)

    try:
        result = binding(role)
        if isinstance(result, testing.Answer) and denied_id and result.error == denied_id:
            raise _Denied(denied_id)
    except Exception as exc:
        if not is_denial(exc):
            raise AssertionError(
                f"calling `{contract}` as `{role}` raised {exc!r}, which is not a denial "
                f"(expected {denial} or success)"
            ) from exc
        if allowed:
            _fail(f"role `{role}` may call `{contract}`, but was denied")
        talk.denied = True
        if f"{spec.feature}:{contract}" not in talk.contracts and not not_seen():
            _fail(
                f"nobody saw what the refused call of `{contract}` did: the binding must use "
                f"the contract with sdd.testing.contract({contract!r}, ...)"
            )
        return
    if not allowed:
        _fail(
            f"role `{role}` may not call `{contract}`, but the call succeeded (expected {denial})"
        )
