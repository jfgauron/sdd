"""Every language passes the same checks (`sdd init --language <name>`).

Without a language's toolchain, its toolchain tests are skipped. sdd's devcontainer
has every toolchain; `scripts/check-language.sh <name>` runs these tests for one
language in that language's own image.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
from pathlib import Path

import pytest
from conftest import ROOT

from sdd import load_spec
from sdd.cli import main
from sdd.languages import BASE_IMAGE, Language, detect, dev_dockerfile, languages

RUNTIMES = ROOT / "src" / "sdd" / "runtimes"
CACHE = ROOT / ".cache"
COVERAGE = "greeting: 3/3 spec items covered"
BUILD_OUTPUT = shutil.ignore_patterns(
    "target", "node_modules", "bin", "obj", "build", "vendor", "*.lock", "go.sum"
)

# SDD_LANGUAGES=go,java limits the run to those languages.
_only = {n for n in os.environ.get("SDD_LANGUAGES", "").split(",") if n}
LANGS = [lang for lang in languages().values() if not _only or lang.name in _only]
param = pytest.mark.parametrize("lang", LANGS, ids=[lang.name for lang in LANGS])


def needs_toolchain(lang: Language) -> None:
    if lang.toolchain_command and shutil.which(lang.toolchain_command) is None:
        pytest.skip(f"{lang.title} toolchain is not installed ({lang.toolchain_command})")


def run(command: str, cwd: Path, lang: Language) -> subprocess.CompletedProcess[str]:
    cache = CACHE / lang.name
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    env.update({k: v.format(cache=cache) for k, v in lang.command_env.items()})
    return subprocess.run(
        command,
        shell=True,
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=1800,
    )


def output(result: subprocess.CompletedProcess[str]) -> str:
    text = result.stdout + "\n" + result.stderr
    return text if len(text) < 12000 else text[:2000] + "\n...\n" + text[-10000:]


_projects: dict[str, Path] = {}


@pytest.fixture
def project(lang, tmp_path_factory) -> Path:
    """A generated project (one per language for the whole session)."""
    if lang.name not in _projects:
        path = tmp_path_factory.mktemp(lang.name) / "billing-service"
        assert main(["init", str(path), "--language", lang.name]) == 0
        _projects[lang.name] = path
    return _projects[lang.name]


_prepared: dict[str, Path] = {}


@pytest.fixture
def prepared(lang, project) -> Path:
    """The generated project after its setup command (dependencies installed)."""
    needs_toolchain(lang)
    if lang.name not in _prepared:
        if lang.setup_command:
            result = run(lang.setup_command, project, lang)
            assert result.returncode == 0, output(result)
        _prepared[lang.name] = project
    return _prepared[lang.name]


# --- generated files ----------------------------------------------------------------


@param
def test_project_has_its_files(lang, project):
    for rel in lang.files:
        path = project / rel.format(
            package="billing_service",
            kebab="billing-service",
            pascal="BillingService",
            camel="billingService",
        )
        assert path.is_file(), rel
    assert (project / lang.vendor_dir / "pyproject.toml").is_file()
    if lang.runtime:
        runtime = project / lang.vendor_dir / "src" / "sdd" / "runtimes" / lang.runtime
        assert runtime.is_dir()


@param
def test_example_spec_names_the_example_code(lang, project):
    spec = load_spec(project / "spec" / "greeting.spec.yaml")
    target = lang.example_target.format(
        package="billing_service",
        kebab="billing-service",
        pascal="BillingService",
        camel="billingService",
    )
    assert spec.contracts["greet"].target == target
    source = lang.example_source.format(package="billing_service")
    assert "Hello, " in (project / source).read_text()


@param
def test_devcontainer(lang, project):
    config = json.loads((project / ".devcontainer" / "devcontainer.json").read_text())
    assert "mounts" not in config
    assert config["postCreateCommand"].startswith(f"pip install ./{lang.vendor_dir} && ")
    assert config["build"] == {"dockerfile": "Dockerfile"}
    dockerfile = (project / ".devcontainer" / "Dockerfile").read_text()
    assert f"FROM {BASE_IMAGE}" in dockerfile
    assert " strace " in dockerfile, "`sdd test` needs it"
    installer = project / ".devcontainer" / "install-toolchain.sh"
    assert installer.is_file() == bool(lang.installer)


@param
def test_project_is_self_contained(lang, project):
    for path in project.rglob("*"):
        if path.is_file():
            assert f"{ROOT}/".encode() not in path.read_bytes(), path


@param
def test_guide_is_detected_from_the_project(lang, project, monkeypatch, capsys):
    monkeypatch.chdir(project)
    assert detect(project) == lang
    assert main(["guide"]) == 0
    assert f"## Tests ({lang.title}" in capsys.readouterr().out


@param
def test_language_folder_is_complete(lang):
    assert (lang.folder / "guide.md").read_text().startswith(f"## Tests ({lang.title}")
    for template in lang.files.values():
        assert (lang.folder / template).resolve().is_file(), template
    if lang.runtime:
        assert (RUNTIMES / lang.runtime).is_dir()
    if lang.toolchain_command is None or lang.toolchain_command != "python3":
        assert lang.installer is not None, "non-Python toolchains need install-toolchain.sh"


@pytest.mark.skipif(bool(_only), reason="checks every language")
def test_dev_dockerfile_is_up_to_date():
    path = ROOT / ".devcontainer" / "Dockerfile"
    assert path.read_text() == dev_dockerfile(), (
        "regenerate it: python -m sdd.languages > .devcontainer/Dockerfile"
    )


# --- toolchain ----------------------------------------------------------------------


@param
def test_runtime_passes_its_own_tests(lang, tmp_path):
    if not lang.runtime_test:
        pytest.skip(f"{lang.title} has no separate runtime tests")
    needs_toolchain(lang)
    copy = tmp_path / lang.runtime
    shutil.copytree(RUNTIMES / lang.runtime, copy, ignore=BUILD_OUTPUT)
    result = run(f"sdd test -- sh -c {shlex.quote(lang.runtime_test)}", copy, lang)
    assert result.returncode == 0, output(result)


@param
def test_project_passes_its_own_strict_suite(lang, prepared):
    """The usual command of the language looks at the side effects by itself."""
    result = run(lang.test_command, prepared, lang)
    assert result.returncode == 0, output(result)
    assert COVERAGE in result.stdout + result.stderr, output(result)


@param
def test_project_passes_with_sdd_test(lang, prepared):
    result = run("sdd test", prepared, lang)
    assert result.returncode == 0, output(result)
    assert COVERAGE in result.stdout + result.stderr, output(result)


@param
def test_side_effects_are_unproven_when_nobody_looks(lang, prepared):
    result = run(f"export SDD_UNSEEN='nobody saw it'; {lang.test_command}", prepared, lang)
    text = result.stdout + result.stderr
    assert result.returncode != 0, output(result)
    assert "unproven FR-001" in text and "nobody saw" in text, output(result)


@param
def test_project_fails_when_code_does_something_undeclared(lang, prepared, tmp_path):
    broken = tmp_path / "broken"
    shutil.copytree(prepared, broken, symlinks=True)
    source = broken / lang.example_source.format(package="billing_service")
    source.write_text(source.read_text().replace("greetings.log", "other.log"))
    result = run(lang.test_command, broken, lang)
    text = result.stdout + result.stderr
    assert result.returncode != 0, output(result)
    assert "undeclared created file `other.log`" in text, output(result)


@param
def test_project_passes_its_checks(lang, prepared):
    for command in lang.check_commands:
        result = run(command, prepared, lang)
        assert result.returncode == 0, f"{command}:\n{output(result)}"


@param
def test_project_fails_when_code_breaks_the_spec(lang, prepared, tmp_path):
    broken = tmp_path / "broken"
    shutil.copytree(prepared, broken, symlinks=True)
    source = broken / lang.example_source.format(package="billing_service")
    text = source.read_text()
    assert "Hello, " in text
    source.write_text(text.replace("Hello, ", "Hi, "))
    result = run("sdd test", broken, lang)
    assert result.returncode != 0, output(result)
    assert "Hi, Ada!" in result.stdout + result.stderr, output(result)


# --- C# -------------------------------------------------------------------------------

csharp = pytest.mark.parametrize(
    "lang", [lang for lang in LANGS if lang.name == "csharp"], ids=lambda lang: lang.name
)


@csharp
@pytest.mark.parametrize("parallel", ["", "All", "Children", "Self"])
def test_csharp_strict_failure_is_a_failing_test(lang, prepared, tmp_path, parallel):
    """`dotnet test` counts test cases only: strict mode fails the one that ends last."""
    uncovered = tmp_path / "uncovered"
    shutil.copytree(prepared, uncovered, symlinks=True)
    tests = uncovered / "tests" / "SpecTests.cs"
    text = tests.read_text()
    assert '.Test("FR-002", ABlankNameIsRejected)' in text
    text = text.replace('\n        .Test("FR-002", ABlankNameIsRejected)', "")
    if parallel:
        fixture = "public class SpecTests"
        text = text.replace(fixture, f"[Parallelizable(ParallelScope.{parallel})]\n{fixture}")
    tests.write_text(text)
    result = run("sdd test", uncovered, lang)
    text = result.stdout + result.stderr
    assert result.returncode != 0, output(result)
    assert "Failed!" in text and "Passed!" not in text, output(result)
    if not parallel:
        assert "Failed sdd::coverage" in text, output(result)
    assert "greeting: 2/3 spec items covered" in text, output(result)
    assert "strict: some spec items are not covered" in text, output(result)


@csharp
def test_csharp_filtered_run_reports_coverage_without_strict(lang, prepared):
    result = run(f'sdd test -- {lang.test_command} --filter "Name~BR-001"', prepared, lang)
    text = result.stdout + result.stderr
    assert result.returncode == 0, output(result)
    assert "sdd::coverage" not in text, output(result)
    assert "strict not enforced: tests were filtered" in text, output(result)
