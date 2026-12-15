from __future__ import annotations

import pytest
import yaml
from conftest import EXAMPLE_SPEC

from sdd import Spec, load_spec
from sdd.cli import main
from sdd.context import slice_spec, to_yaml


@pytest.fixture(scope="module")
def spec() -> Spec:
    return load_spec(EXAMPLE_SPEC)


def test_requirement_brings_in_what_it_references(spec):
    sliced = slice_spec(spec, ["FR-001"])
    assert set(sliced.requirements) == {"FR-001"}
    assert set(sliced.contracts) == {"place_order"}
    assert set(sliced.rules) == {"BR-001", "BR-002"}
    assert set(sliced.states) == {"order"}
    # raised by place_order, plus errors used in the rules' decision tables
    assert set(sliced.errors) == {"ERR-001", "ERR-002", "ERR-004", "ERR-006", "ERR-007"}
    assert sliced.security.authz == {"customer": ["place_order"]}
    assert set(sliced.performance) == {"place_order"}


def test_requirement_does_not_bring_in_siblings(spec):
    assert set(slice_spec(spec, ["FR-003"]).requirements) == {"FR-003"}


def test_contract_brings_in_its_requirements(spec):
    sliced = slice_spec(spec, ["cancel_order"])
    assert set(sliced.requirements) == {"FR-005"}
    assert sliced.security.authz == {
        "customer": ["cancel_order"],
        "support_agent": ["cancel_order"],
    }


def test_slice_is_a_valid_spec(spec):
    for ids in (["FR-001"], ["cancel_order"], ["BR-002"], ["ERR-005"], ["order"]):
        Spec.model_validate(slice_spec(spec, ids).model_dump())


def test_unknown_id_raises(spec):
    with pytest.raises(KeyError):
        slice_spec(spec, ["FR-999"])


def test_yaml_round_trips_and_keeps_multiline_text_readable(spec):
    text = to_yaml(slice_spec(spec, ["FR-001"]))
    assert "description: |" in text
    assert Spec.model_validate(yaml.safe_load(text)) == slice_spec(spec, ["FR-001"])


def test_cli_context(capsys):
    assert main(["context", str(EXAMPLE_SPEC), "FR-003"]) == 0
    out = capsys.readouterr().out
    assert "FR-003:" in out and "FR-001:" not in out


def test_cli_context_markdown(capsys):
    assert main(["context", str(EXAMPLE_SPEC), "FR-005", "--format", "md"]) == 0
    assert "### FR-005: Cancel an order before payment" in capsys.readouterr().out


def test_cli_context_unknown_id(capsys):
    assert main(["context", str(EXAMPLE_SPEC), "FR-999"]) == 2
    assert "Known: FR-001" in capsys.readouterr().err
