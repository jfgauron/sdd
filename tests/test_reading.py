"""A key that is written twice is an error, not a silent loss of the first one."""

from __future__ import annotations

import pytest

from sdd.cli import main
from sdd.loader import SpecError, load_spec
from sdd.wiring import WiringError, load_wiring

HEAD = "feature: x\ntitle: X\nsummary: s\n"
ERROR = "{ title: T, code: C, when: w }"


@pytest.mark.parametrize(
    "text, key, lines",
    [
        (f"errors:\n  ERR-001: {ERROR}\n  ERR-001: {ERROR}\n", "ERR-001", (5, 6)),
        ("errors: {}\nrules: {}\nerrors: {}\n", "errors", (4, 6)),
        ("contracts: { go: {}, go: {} }\n", "go", (4, 4)),
        ("contracts:\n  go:\n    outcomes:\n      0: {}\n      1: {}\n      0: {}\n", "0", (7, 9)),
    ],
)
def test_a_key_that_is_there_twice_is_refused(tmp_path, capsys, text, key, lines):
    file = tmp_path / "x.spec.yaml"
    file.write_text(HEAD + text)

    assert main(["validate", str(file)]) == 1

    told = f"`{key}` is there twice: on line {lines[0]} and on line {lines[1]}"
    assert told in capsys.readouterr().err


def test_a_key_can_replace_one_of_a_merged_mapping(tmp_path):
    file = tmp_path / "x.spec.yaml"
    file.write_text(
        HEAD + "errors:\n"
        f"  ERR-001: &base {ERROR}\n"
        "  ERR-002: &second { <<: *base, code: D }\n"
        "  ERR-003: { <<: *second, code: E }\n"
    )

    errors = load_spec(file).errors

    assert [e.code for e in errors.values()] == ["C", "D", "E"]


def test_a_key_that_is_there_twice_in_a_json_schema(tmp_path):
    (tmp_path / "in.json").write_text('{"type": "string", "type": "object"}')
    file = tmp_path / "x.spec.yaml"
    file.write_text(
        HEAD + "contracts:\n  go:\n    kind: function\n    description: d\n"
        "    input: { $ref: in.json }\n"
    )

    with pytest.raises(SpecError, match=r"in\.json: `type` is there twice"):
        load_spec(file)


def test_a_service_that_is_there_twice_in_the_wiring(tmp_path):
    file = tmp_path / "wiring.yaml"
    file.write_text("services:\n  db: { real: redis }\n  db: { real: redis }\n")

    with pytest.raises(WiringError, match="`db` is there twice: on line 2 and on line 3"):
        load_wiring(file)
