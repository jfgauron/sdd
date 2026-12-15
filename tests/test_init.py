from __future__ import annotations

import json
import tomllib
from pathlib import Path

import pytest
from conftest import ROOT

import sdd
from sdd import load_spec
from sdd.cli import main
from sdd.scaffold import package_name

BUILD_OUTPUT = {"__pycache__", "target", "Cargo.lock"}

SDD_PACKAGE = Path(sdd.__file__).resolve().parent


@pytest.fixture
def project(tmp_path) -> Path:
    path = tmp_path / "billing-service"
    assert main(["init", str(path)]) == 0
    return path


def test_init_creates_a_complete_project(project):
    for rel in [
        ".devcontainer/devcontainer.json",
        ".gitignore",
        "AGENTS.md",
        "README.md",
        "pyproject.toml",
        "spec/greeting.spec.yaml",
        "src/billing_service/__init__.py",
        "src/billing_service/greeting.py",
        "tests/conftest.py",
        "tests/test_greeting.py",
        "vendor/sdd/pyproject.toml",
        "vendor/sdd/src/sdd/pytest_plugin.py",
    ]:
        assert (project / rel).is_file(), rel

    pyproject = tomllib.loads((project / "pyproject.toml").read_text())
    assert pyproject["project"]["name"] == "billing-service"
    assert pyproject["tool"]["pytest"]["ini_options"]["sdd_specs"] == ["spec"]
    assert pyproject["tool"]["pytest"]["ini_options"]["sdd_strict"] is True

    spec = load_spec(project / "spec" / "greeting.spec.yaml")
    assert spec.contracts["greet"].target == "billing_service.greeting:greet"


def test_project_is_self_contained(project):
    config = json.loads((project / ".devcontainer" / "devcontainer.json").read_text())
    assert "mounts" not in config
    assert config["postCreateCommand"].startswith("pip install ./vendor/sdd && ")
    for path in project.rglob("*"):
        if path.is_file():
            assert f"{ROOT}/".encode() not in path.read_bytes(), f"{path} refers to {ROOT}"


def test_vendored_sdd_is_an_exact_installable_copy(project):
    vendored = project / "vendor" / "sdd" / "src" / "sdd"
    for source in SDD_PACKAGE.rglob("*"):
        rel = source.relative_to(SDD_PACKAGE)
        if source.is_file() and not BUILD_OUTPUT & {*rel.parts, source.name}:
            copy = vendored / rel
            assert copy.read_bytes() == source.read_bytes(), copy
    assert not list(vendored.rglob("__pycache__"))
    assert (vendored / "runtimes" / "rust" / "Cargo.toml").is_file()
    assert not list(vendored.rglob("Cargo.lock")) and not list(vendored.rglob("target"))

    meta = tomllib.loads((project / "vendor" / "sdd" / "pyproject.toml").read_text())
    assert meta["project"]["version"] == sdd.__version__
    assert meta["project"]["entry-points"]["pytest11"] == {"sdd": "sdd.pytest_plugin"}
    assert meta["project"]["scripts"] == {"sdd": "sdd.cli:main"}
    deps = " ".join(meta["project"]["dependencies"])
    assert "pydantic" in deps and "jsonschema" in deps and "pytest" not in deps


def test_vendor_refreshes_the_copy(project):
    stale = project / "vendor" / "sdd" / "src" / "sdd" / "removed_module.py"
    stale.write_text("old")
    (project / "vendor" / "sdd" / "src" / "sdd" / "cli.py").write_text("edited")
    assert main(["vendor", str(project)]) == 0
    assert not stale.exists()
    assert (project / "vendor/sdd/src/sdd/cli.py").read_bytes() == (
        SDD_PACKAGE / "cli.py"
    ).read_bytes()


def test_vendor_needs_a_project(tmp_path):
    assert main(["vendor", str(tmp_path)]) == 1


def test_init_refuses_to_overwrite(tmp_path, capsys):
    assert main(["init", str(tmp_path), "--name", "demo"]) == 0
    assert main(["init", str(tmp_path), "--name", "demo"]) == 1
    assert "already exists" in capsys.readouterr().err
    assert main(["init", str(tmp_path), "--name", "demo", "--force"]) == 0


def test_init_keeps_unrelated_files(tmp_path):
    (tmp_path / "notes.txt").write_text("mine")
    assert main(["init", str(tmp_path), "--name", "demo"]) == 0
    assert (tmp_path / "notes.txt").read_text() == "mine"


@pytest.mark.parametrize(
    ("name", "package"), [("Billing Service", "billing_service"), ("api-v2", "api_v2")]
)
def test_package_name(name, package):
    assert package_name(name) == package


def test_package_name_rejects_unusable_names():
    with pytest.raises(ValueError):
        package_name("2fast")
