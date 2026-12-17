from __future__ import annotations

import re

from sdd import load_spec
from sdd.cli import main


def test_new_creates_a_valid_skeleton(tmp_path):
    assert main(["new", "--kind", "http", "demo-feature", "-d", str(tmp_path)]) == 0
    path = tmp_path / "demo_feature.spec.yaml"
    spec = load_spec(path)
    assert spec.feature == "demo-feature"
    assert spec.title == "Demo feature"


def test_new_quotes_titles_safely(tmp_path):
    assert (
        main(["new", "--kind", "http", "x", "-d", str(tmp_path), "--title", 'Tricky: "title" #1'])
        == 0
    )
    assert load_spec(tmp_path / "x.spec.yaml").title == 'Tricky: "title" #1'


def test_new_refuses_to_overwrite(tmp_path):
    assert main(["new", "--kind", "http", "demo", "-d", str(tmp_path)]) == 0
    assert main(["new", "--kind", "http", "demo", "-d", str(tmp_path)]) == 1
    assert main(["new", "--kind", "http", "demo", "-d", str(tmp_path), "--force"]) == 0


def test_new_rejects_bad_feature_name(tmp_path):
    assert main(["new", "--kind", "http", "Bad Name", "-d", str(tmp_path)]) == 2


def test_guide_prints(capsys):
    assert main(["guide"]) == 0
    assert "sdd validate" in capsys.readouterr().out


def test_guide_example_is_a_valid_spec(tmp_path, capsys):
    main(["guide"])
    guide = capsys.readouterr().out
    example = re.search(r"```yaml\n(.*?)```", guide, re.DOTALL).group(1)
    path = tmp_path / "example.spec.yaml"
    path.write_text(example)
    spec = load_spec(path)
    assert set(spec.requirements) == {"FR-001", "FR-002"}
