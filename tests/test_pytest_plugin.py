"""Tests for the pytest plugin, run against small throwaway projects."""

from __future__ import annotations

import subprocess
import sys
import textwrap

import pytest
from conftest import EXAMPLE_PROJECT

SPEC = """
feature: calc
title: Calc
summary: A tiny feature for plugin tests.
requirements:
  FR-001:
    title: Add numbers
    description: Adds two integers.
    contract: add
    scenarios: [{given: 1 and 2, when: they are added, then: the result is 3}]
    side_effects: {events: [Added]}
contracts:
  add:
    target: calc_impl:add
    description: Adds two integers.
    input:
      type: object
      additionalProperties: false
      required: [a, b]
      properties: {a: {type: integer}, b: {type: integer}}
    output: {type: integer}
    raises: [ERR-001, ERR-003]
rules:
  BR-001:
    title: Sign
    description: The sign of a number below 1000.
    inputs: [n]
    outputs: [sign]
    decision_table:
      - {n: -5, sign: negative}
      - {n: 0, sign: zero}
      - {n: 7, sign: positive}
      - {n: 1000, error: ERR-001}
states:
  door:
    initial: closed
    transitions: {closed: [open], open: [closed]}
errors:
  ERR-001: {title: Too big, code: TOO_BIG, when: A number is 1000 or more.}
  ERR-002: {title: Unused, code: UNUSED, when: Never.}
  ERR-003: {title: Forbidden, code: FORBIDDEN, when: The role may not call it.}
security:
  authz: {user: [add], guest: []}
  denied_error: ERR-003
performance:
  add: {p95_ms: 1000}
"""

IMPL = """
class CalcError(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code

def add(a, b, events=None, role="user"):
    if role != "user":
        raise CalcError("FORBIDDEN")
    if a >= 1000 or b >= 1000:
        raise CalcError("TOO_BIG")
    if events is not None:
        events.event("Added")
    return a + b

def sign(n):
    if n >= 1000:
        raise CalcError("TOO_BIG")
    return "negative" if n < 0 else "zero" if n == 0 else "positive"

class Door:
    def __init__(self, state):
        self.state = state
    def go(self, target):
        if target == self.state:
            raise ValueError("already there")
        self.state = target
"""

BINDINGS = """
import calc_impl
from sdd.testing import authorization, performance, rule, state_machine

@rule("BR-001")
def sign(n):
    return {"sign": calc_impl.sign(n)}

@state_machine("door")
class DoorBinding:
    def start(self, state):
        return calc_impl.Door(state)
    def apply(self, door, target):
        door.go(target)
    def state_of(self, door):
        return door.state

@performance("add")
def add_timing():
    return lambda: calc_impl.add(1, 2)

@authorization("add")
def add_as(role, effects):
    calc_impl.add(1, 2, events=effects, role=role)
"""

TESTS = """
import pytest
import calc_impl

@pytest.mark.spec("FR-001")
def test_add(sdd_contract, sdd_effects):
    add = sdd_contract("add", lambda a, b: calc_impl.add(a, b, events=sdd_effects))
    assert add({"a": 1, "b": 2}) == 3
    sdd_effects.verify()
"""

GENERATED = 11  # add[schema|target|performance|as-user|as-guest], BR-001[1-4], door[closed|open]


def make_project(pytester, *, spec=SPEC, impl=IMPL, bindings=BINDINGS, tests=TESTS, ini=""):
    pytester.makeini("[pytest]\nsdd_specs = spec\n" + textwrap.dedent(ini))
    (pytester.path / "spec").mkdir()
    (pytester.path / "spec" / "calc.spec.yaml").write_text(spec)
    pytester.makepyfile(calc_impl=impl)
    pytester.makeconftest(bindings)
    pytester.makepyfile(test_calc=tests)
    pytester.syspathinsert()


def test_everything_passes_and_is_covered(pytester):
    make_project(pytester)
    result = pytester.runpytest("--sdd-strict")
    result.assert_outcomes(passed=1 + GENERATED)
    result.stdout.fnmatch_lines(["*sdd spec coverage*", "calc: 5/5 spec items covered"])
    assert result.ret == 0


def test_plugin_is_inactive_without_configuration(pytester):
    pytester.makepyfile(test_plain="def test_ok():\n    assert True\n")
    result = pytester.runpytest()
    result.assert_outcomes(passed=1)
    assert "sdd spec coverage" not in result.stdout.str()


def test_unknown_marker_id_is_a_usage_error(pytester):
    make_project(pytester, tests=TESTS.replace('spec("FR-001")', 'spec("FR-042")'))
    result = pytester.runpytest()
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(["*unknown spec item 'FR-042'*"])


def test_binding_for_unknown_rule_is_a_usage_error(pytester):
    make_project(pytester, bindings=BINDINGS.replace('rule("BR-001")', 'rule("BR-009")'))
    result = pytester.runpytest()
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(["*@rule('BR-009')*"])


def test_missing_requirement_test_fails_only_in_strict_mode(pytester):
    make_project(pytester, tests="def test_nothing():\n    pass\n")
    lenient = pytester.runpytest()
    assert lenient.ret == 0
    lenient.stdout.fnmatch_lines(["calc: 4/5 spec items covered", "*missing*FR-001*"])
    strict = pytester.runpytest("--sdd-strict")
    assert strict.ret == pytest.ExitCode.TESTS_FAILED
    strict.stdout.fnmatch_lines(["*sdd_strict: some spec items are not covered*"])


def test_strict_mode_is_not_enforced_on_partial_runs(pytester):
    make_project(pytester, tests="def test_nothing():\n    pass\n")
    result = pytester.runpytest("--sdd-strict", "-k", "BR-001")
    assert result.ret == 0
    result.stdout.fnmatch_lines(["*sdd_strict not enforced*"])


def test_missing_binding_is_skipped_and_reported(pytester):
    make_project(pytester, bindings=BINDINGS.split('@state_machine("door")')[0])
    result = pytester.runpytest("-rs")
    result.assert_outcomes(passed=1 + GENERATED - 5, skipped=5)
    result.stdout.fnmatch_lines(
        ["*skipped*state machine `door`*@sdd.testing.state_machine('door')*"]
    )


def test_wrong_rule_output_fails_with_the_difference(pytester):
    make_project(pytester, impl=IMPL.replace('"zero" if n == 0', '"positive" if n == 0'))
    result = pytester.runpytest()
    result.assert_outcomes(passed=GENERATED, failed=1)
    result.stdout.fnmatch_lines(["*BR-001 row 2 (n=0)*", "*sign: expected 'zero', got 'positive'*"])


def test_rule_row_expecting_an_error(pytester):
    make_project(
        pytester, impl=IMPL.replace('raise CalcError("TOO_BIG")\n    return "neg', 'return "neg')
    )
    result = pytester.runpytest()
    result.stdout.fnmatch_lines(["*BR-001 row 4 (n=1000): expected ERR-001*"])


def test_forbidden_transition_accepted_fails(pytester):
    make_project(pytester, impl=IMPL.replace('raise ValueError("already there")', "pass"))
    result = pytester.runpytest()
    result.stdout.fnmatch_lines(["*closed -> closed is forbidden but was accepted*"])


def test_undeclared_side_effect_fails(pytester):
    make_project(
        pytester,
        tests=TESTS.replace(
            "sdd_effects.verify()", 'sdd_effects.event("Oops")\n    sdd_effects.verify()'
        ),
    )
    result = pytester.runpytest()
    result.assert_outcomes(passed=GENERATED, failed=1)
    result.stdout.fnmatch_lines(["*undeclared event `Oops`*"])


def test_contract_input_is_validated(pytester):
    make_project(pytester, tests=TESTS.replace('{"a": 1, "b": 2}', '{"a": 1, "b": "2"}'))
    result = pytester.runpytest()
    result.stdout.fnmatch_lines(
        ["*add input violates its schema*", "*b: '2' is not of type 'integer'*"]
    )


def test_forbidden_role_that_gets_through_fails(pytester):
    make_project(pytester, impl=IMPL.replace('if role != "user":', "if False:"))
    result = pytester.runpytest()
    result.assert_outcomes(passed=GENERATED, failed=1)
    result.stdout.fnmatch_lines(
        ["*role `guest` may not call `add`, but the call succeeded (expected ERR-003 (FORBIDDEN))*"]
    )


def test_allowed_role_that_is_denied_fails(pytester):
    make_project(pytester, impl=IMPL.replace('if role != "user":', "if True:"))
    result = pytester.runpytest()
    result.stdout.fnmatch_lines(["*role `user` may call `add`, but was denied*"])


def test_denial_with_the_wrong_error_fails(pytester):
    make_project(
        pytester, impl=IMPL.replace('raise CalcError("FORBIDDEN")', 'raise CalcError("TOO_BIG")')
    )
    result = pytester.runpytest()
    result.stdout.fnmatch_lines(["*calling `add` as `guest` raised*which is not a denial*"])


def test_refused_call_with_side_effects_fails(pytester):
    audit_first = 'def add(a, b, events=None, role="user"):\n    if events is not None:\n        events.event("Audit")\n'
    make_project(
        pytester, impl=IMPL.replace('def add(a, b, events=None, role="user"):\n', audit_first)
    )
    result = pytester.runpytest()
    result.stdout.fnmatch_lines(
        [
            "*role `guest` was refused `add`, but the refused call had side effects:*",
            "*undeclared event `Audit`*",
        ]
    )


def test_authorization_binding_without_effects_still_works(pytester):
    make_project(
        pytester,
        bindings=BINDINGS.replace("def add_as(role, effects):", "def add_as(role):").replace(
            "events=effects, ", ""
        ),
    )
    result = pytester.runpytest("--sdd-strict")
    result.assert_outcomes(passed=1 + GENERATED)


def test_bad_target_fails(pytester):
    make_project(pytester, spec=SPEC.replace("calc_impl:add", "calc_impl:plus"))
    result = pytester.runpytest()
    result.stdout.fnmatch_lines(["*target 'calc_impl:plus' cannot be resolved*"])


def test_invalid_spec_is_a_usage_error(pytester):
    make_project(pytester, spec=SPEC.replace("feature: calc", "feature: Calc"))
    result = pytester.runpytest()
    assert result.ret == pytest.ExitCode.USAGE_ERROR


def test_example_project_passes_in_strict_mode():
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-q"],
        cwd=EXAMPLE_PROJECT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "order-placement: 12/12 spec items covered" in result.stdout


# --- automatic side-effect check ---------------------------------------------------------


def test_test_that_does_not_verify_is_verified_automatically(pytester):
    make_project(pytester, tests=TESTS.replace("    sdd_effects.verify()\n", ""))
    result = pytester.runpytest("--sdd-strict")
    result.assert_outcomes(passed=1 + GENERATED)


def test_automatic_check_reports_wrong_effects(pytester):
    make_project(
        pytester,
        tests=TESTS.replace("    sdd_effects.verify()\n", '    sdd_effects.event("Added")\n'),
    )
    result = pytester.runpytest()
    result.assert_outcomes(passed=GENERATED, failed=1)
    result.stdout.fnmatch_lines(
        [
            "*side effects do not match FR-001 (checked after the test, which did not call "
            "verify() or assert_none()):*",
            "*event `Added`: expected 1, emitted 2*",
        ]
    )


def test_test_without_the_effects_fixture_is_checked_against_nothing(pytester):
    tests = """
import pytest
import calc_impl

@pytest.mark.spec("FR-001")
def test_add():
    assert calc_impl.add(1, 2) == 3
"""
    make_project(pytester, tests=tests)
    result = pytester.runpytest()
    result.assert_outcomes(passed=GENERATED, failed=1)
    result.stdout.fnmatch_lines(
        [
            "*side effects do not match FR-001 (checked after the test, which did not use "
            "the sdd_effects fixture):*",
            "*expected event `Added`, not emitted*",
        ]
    )


def test_assert_none_replaces_the_automatic_check(pytester):
    tests = """
import pytest

@pytest.mark.spec("FR-001")
def test_add_refused(sdd_effects):
    sdd_effects.assert_none()
"""
    make_project(pytester, tests=tests)
    result = pytester.runpytest()
    result.assert_outcomes(passed=1 + GENERATED)


def test_failing_test_keeps_its_own_failure(pytester):
    make_project(
        pytester, tests=TESTS.replace("    sdd_effects.verify()\n", "    assert False, 'own'\n")
    )
    result = pytester.runpytest()
    result.assert_outcomes(passed=GENERATED, failed=1)
    result.stdout.fnmatch_lines(["*AssertionError: own*"])
    result.stdout.no_fnmatch_line("*checked after the test*")
