from __future__ import annotations

import json

import pytest
from conftest import EXAMPLE_SPEC
from pydantic import ValidationError

from sdd import Spec, SpecError, load_spec


def test_example_spec_loads_and_resolves_refs():
    spec = load_spec(EXAMPLE_SPEC)
    assert spec.feature == "order-placement"
    assert set(spec.requirements) == {"FR-001", "FR-002", "FR-003", "FR-004", "FR-005"}
    request = spec.contracts["place_order"].input
    assert request["properties"]["cart_id"]["format"] == "uuid"


def test_minimal_spec_is_valid(spec_data):
    spec = Spec.model_validate(spec_data)
    requirement = spec.requirements["FR-001"]
    assert requirement.scenarios[0].given == ["a thing"]
    assert requirement.side_effects is None


def test_empty_side_effects_means_explicitly_none(spec_data):
    spec_data["requirements"]["FR-001"]["side_effects"] = {}
    effects = Spec.model_validate(spec_data).requirements["FR-001"].side_effects
    assert effects is not None and effects.is_empty()


def test_unknown_field_is_rejected(spec_data):
    spec_data["requirements"]["FR-001"]["descripton"] = "typo"
    with pytest.raises(ValidationError, match="descripton"):
        Spec.model_validate(spec_data)


def test_bad_requirement_id_is_rejected(spec_data):
    spec_data["requirements"] = {"REQ-1": spec_data["requirements"]["FR-001"]}
    with pytest.raises(ValidationError):
        Spec.model_validate(spec_data)


def test_undefined_error_reference_is_rejected(spec_data):
    spec_data["contracts"]["do_thing"]["raises"] = ["ERR-999"]
    with pytest.raises(ValidationError, match="ERR-999"):
        Spec.model_validate(spec_data)


def test_authz_must_name_known_contracts(spec_data):
    spec_data["security"] = {"authz": {"admin": ["delete_everything"]}}
    with pytest.raises(ValidationError, match="delete_everything"):
        Spec.model_validate(spec_data)


def test_state_machine_targets_must_be_declared(spec_data):
    spec_data["states"] = {"thing": {"initial": "new", "transitions": {"new": ["done"]}}}
    with pytest.raises(ValidationError, match="'done' is not a declared state"):
        Spec.model_validate(spec_data)


def test_decision_table_rows_need_every_input(spec_data):
    spec_data["rules"] = {
        "BR-001": {
            "title": "Rule",
            "description": "A rule.",
            "inputs": ["x"],
            "outputs": ["y"],
            "decision_table": [{"y": 1}],
        }
    }
    with pytest.raises(ValidationError, match="missing inputs: x"):
        Spec.model_validate(spec_data)


def test_refs_resolve_relative_to_the_spec_file(tmp_path):
    (tmp_path / "schemas").mkdir()
    (tmp_path / "schemas" / "in.json").write_text(json.dumps({"type": "string"}))
    spec_file = tmp_path / "x.spec.yaml"
    spec_file.write_text(
        "feature: x\ntitle: X\nsummary: s\n"
        "contracts:\n  go:\n    kind: function\n    description: d\n"
        "    input: { $ref: schemas/in.json }\n"
    )
    assert load_spec(spec_file).contracts["go"].input == {"type": "string"}


def test_circular_refs_are_reported(tmp_path):
    (tmp_path / "a.json").write_text(json.dumps({"$ref": "b.json"}))
    (tmp_path / "b.json").write_text(json.dumps({"$ref": "a.json"}))
    spec_file = tmp_path / "x.spec.yaml"
    spec_file.write_text(
        "feature: x\ntitle: X\nsummary: s\n"
        "contracts:\n  go:\n    kind: function\n    description: d\n"
        "    input: { $ref: a.json }\n"
    )
    with pytest.raises(SpecError, match="circular"):
        load_spec(spec_file)


def test_denied_error_must_exist(spec_data):
    spec_data["security"] = {"authz": {"user": ["do_thing"]}, "denied_error": "ERR-009"}
    with pytest.raises(ValidationError, match="ERR-009"):
        Spec.model_validate(spec_data)
