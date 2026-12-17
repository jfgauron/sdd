"""`sdd export`: the JSON document language runtimes read."""

from __future__ import annotations

import json
import shutil

import pytest
from conftest import EXAMPLE_SPEC, ROOT

from sdd.cli import main
from sdd.export import IR_VERSION, export_ir


def test_export_emits_validated_resolved_specs(capsys):
    assert main(["export", str(EXAMPLE_SPEC.parent)]) == 0
    ir = json.loads(capsys.readouterr().out)
    assert ir["sdd_ir"] == IR_VERSION
    [entry] = ir["specs"]
    spec = entry["spec"]
    assert entry["source"].endswith("order_placement.spec.yaml")
    assert spec["feature"] == "order-placement"
    assert spec["security"]["denied_error"] == "ERR-007"
    # file $refs are resolved: runtimes get the schemas inline
    assert spec["contracts"]["place_order"]["input"]["type"] == "object"
    assert "$ref" not in json.dumps(spec["contracts"]["place_order"]["input"])[:20]


def test_side_effect_counts_have_one_form(capsys):
    assert IR_VERSION == 4
    assert main(["export", str(EXAMPLE_SPEC.parent)]) == 0
    requirements = json.loads(capsys.readouterr().out)["specs"][0]["spec"]["requirements"]
    placed = requirements["FR-001"]["side_effects"]
    assert placed["events"] == [{"name": "OrderPlaced", "count": 1}]
    assert placed["external_calls"] == [
        {
            "service": "inventory",
            "operation": "reserve",
            "count": None,
            "when": "once per order line",
        }
    ]
    assert requirements["FR-002"]["side_effects"]["events"] == []


def test_export_to_file(tmp_path):
    out = tmp_path / "ir" / "specs.json"
    assert main(["export", str(EXAMPLE_SPEC), "-o", str(out)]) == 0
    assert json.loads(out.read_text())["specs"][0]["spec"]["feature"] == "order-placement"


def test_export_rejects_duplicate_features(tmp_path, capsys):
    for name in ("a", "b"):
        shutil.copy(EXAMPLE_SPEC, tmp_path / f"{name}.spec.yaml")
        shutil.copytree(EXAMPLE_SPEC.parent / "schemas", tmp_path / "schemas", dirs_exist_ok=True)
    assert main(["export", str(tmp_path)]) != 0


def test_export_needs_specs(tmp_path):
    with pytest.raises(Exception, match="no spec files"):
        export_ir([tmp_path])


def test_invalid_contract_schema_is_rejected(spec_data):
    from pydantic import ValidationError

    from sdd.model import Spec

    contract = next(iter(spec_data["contracts"].values()))
    contract["input"] = {"type": "objekt"}
    with pytest.raises(ValidationError, match="input is not valid JSON Schema"):
        Spec.model_validate(spec_data)


def test_every_kind_of_contract_has_one_form(capsys):
    assert main(["export", str(ROOT / "examples" / "shop" / "spec" / "shop.spec.yaml")]) == 0
    contracts = json.loads(capsys.readouterr().out)["specs"][0]["spec"]["contracts"]
    form = {name: (c["mode"], c["outcomes"], c["roles"]) for name, c in contracts.items()}
    assert form["place_order"] == ("exchange", ["201", "403", "409", "422"], True)
    assert form["settings"] == ("deliver", ["accepted", "rejected"], False)
    assert contracts["place_order"]["raises"] == ["ERR-006", "ERR-002", "ERR-003", "ERR-004"]
    assert set(contracts["report"]["input"]["properties"]) >= {"day", "--title", "environment"}
