"""Coverage proves that tests used the interfaces, and saw all their outcomes."""

from __future__ import annotations

import subprocess
import sys

import pytest
from conftest import ROOT

SPEC = """
feature: tool
title: Tool
summary: A command.
contracts:
  run_it:
    kind: cli
    description: Runs.
    command: ./tool
    arguments: { code: { type: integer, required: true } }
    outcomes:
      0: {}
      1: { errors: [ERR-001] }
  add:
    kind: function
    description: Adds.
    input: {}
errors:
  ERR-001: { title: Bad, code: BAD, when: x }
requirements:
  FR-001:
    title: Run it
    contract: run_it
    description: d
    scenarios: [{ given: a, when: b, then: c }]
  FR-002:
    title: Add
    contract: add
    description: d
    scenarios: [{ given: a, when: b, then: c }]
"""
ADD = """
@pytest.mark.spec("FR-002")
def test_add(sdd_contract):
    assert sdd_contract("add", lambda a: a + 1)({"a": 1}) == 2
"""


@pytest.fixture
def run(pytester):
    tool = pytester.path / "tool"
    tool.write_text("#!/bin/sh\nexit $1\n")
    tool.chmod(0o755)
    pytester.makeini("[pytest]\nsdd_specs = .\nsdd_strict = true\n")
    (pytester.path / "tool.spec.yaml").write_text(SPEC)

    def run_tests(tests):
        pytester.makepyfile("import pytest\n" + tests)
        return pytester.runpytest("-p", "no:cacheprovider")

    return run_tests


def test_a_test_that_uses_every_outcome_covers_everything(run):
    result = run(
        ADD
        + """
@pytest.mark.spec("FR-001")
def test_run(sdd_contract):
    tool = sdd_contract("run_it")
    assert tool({"code": 0}).expect(0).exit_code == 0
    assert tool({"code": 1}).expect("ERR-001").outcome == "1"
"""
    )
    assert result.ret == 0
    result.stdout.fnmatch_lines(["*tool: 4/4 spec items covered*"])


def test_an_outcome_that_no_test_saw_fails(run):
    result = run(
        ADD
        + """
@pytest.mark.spec("FR-001")
def test_run(sdd_contract):
    sdd_contract("run_it")({"code": 0}).expect(0)
"""
    )
    assert result.ret == 1
    result.stdout.fnmatch_lines(
        ["*tool: 3/4*", "*missing  outcome 1 of `run_it`  (no passing test saw it)*"]
    )


def test_an_outcome_seen_only_by_a_failing_test_does_not_count(run):
    result = run(
        ADD
        + """
@pytest.mark.spec("FR-001")
def test_run(sdd_contract):
    sdd_contract("run_it")({"code": 1}).expect(0)
"""
    )
    result.stdout.fnmatch_lines(
        ["*expected 0, got outcome 1 (ERR-001)*", "*missing  outcome 1 of `run_it`*"]
    )


def test_a_requirement_test_that_goes_around_the_contract_proves_nothing(run):
    result = run(
        ADD.replace('sdd_contract("add", lambda a: a + 1)({"a": 1})', "1 + 1")
        + """
def test_outcomes(sdd_contract):
    for code in (0, 1):
        sdd_contract("run_it")({"code": code})

@pytest.mark.spec("FR-001")
def test_run():
    pass
"""
    )
    assert result.ret == 1
    result.stdout.fnmatch_lines(
        [
            "*tool: 2/4*",
            "*unproven FR-001 Run it  (no passing test of it used `run_it` through sdd)*",
            "*unproven FR-002 Add *",
        ]
    )


def test_an_interface_is_not_tested_through_a_callable(run):
    result = run(
        """
def test_run(sdd_contract):
    sdd_contract("run_it", lambda code: 0)
"""
    )
    result.stdout.fnmatch_lines(["*sdd uses the real one, not a callable*"])


@pytest.mark.parametrize("name", ["orders", "shop"])
def test_the_examples_pass_in_strict_mode(name):
    if name == "shop":
        pytest.importorskip("grpc_tools")
        pytest.importorskip("shop", reason="pip install -e examples/shop")
    done = subprocess.run(
        [sys.executable, "-m", "sdd", "test", "--"]
        + [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"],
        cwd=ROOT / "examples" / name,
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stdout + done.stderr
