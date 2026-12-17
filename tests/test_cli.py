from __future__ import annotations

from conftest import EXAMPLE_DIR, ROOT

from sdd.cli import main


def test_validate_example():
    assert main(["validate", str(EXAMPLE_DIR)]) == 0


def test_validate_reports_invalid_spec(tmp_path, capsys):
    bad = tmp_path / "bad.spec.yaml"
    bad.write_text("feature: Not A Slug\ntitle: Bad\nsummary: s\n")
    assert main(["validate", str(bad)]) == 1
    assert "bad.spec.yaml" in capsys.readouterr().err


def test_render_then_check(tmp_path):
    out = tmp_path / "docs"
    assert main(["render", str(EXAMPLE_DIR), "-o", str(out)]) == 0
    assert (out / "order-placement.md").is_file()
    assert (out / "index.md").is_file()
    assert main(["render", str(EXAMPLE_DIR), "-o", str(out), "--check"]) == 0

    (out / "order-placement.md").write_text("hand edited")
    assert main(["render", str(EXAMPLE_DIR), "-o", str(out), "--check"]) == 1


def test_committed_json_schema_is_current():
    # If this fails, run: sdd schema -o schema/spec.schema.json
    assert main(["schema", "--check", "-o", str(ROOT / "schema" / "spec.schema.json")]) == 0


def test_a_system_error_is_one_message(tmp_path, capsys):
    tmp_path.chmod(0o500)
    assert main(["init", str(tmp_path), "--name", "demo"]) == 1
    tmp_path.chmod(0o700)
    assert capsys.readouterr().err.startswith("error: ")
