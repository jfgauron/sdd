"""Supported languages, each defined by `templates/languages/<name>/language.toml`.

A language folder holds everything `sdd init --language <name>` needs, so adding a
language touches no Python code:

    language.toml          this definition (below)
    guide.md               the "Tests" section of `sdd guide` for this language
    install-toolchain.sh   installs the toolchain on the devcontainer's Python image
                           (absent when the Python image is enough)
    *.j2                   project templates (rendered with Jinja)

Its test runtime, when it has one, lives in `runtimes/<runtime>/`.

language.toml keys:

    title        display name
    rank         popularity rank (orders listings)
    detect       globs that must all exist in a project for it to be this language;
                 the language matching the most globs wins (TypeScript beats JavaScript)
    runtime      folder under runtimes/ (optional)
    vendor_dir   where the copy of sdd goes (default vendor/sdd; Go and PHP give
                 `vendor/` its own meaning)
    [toolchain]  command (an executable proving the toolchain is installed),
                 env (image environment), path (prepended to PATH)
    [devcontainer]  post_create (run after sdd is installed), extensions, settings
    [commands]   test (run the project's tests), check (lint/format commands),
                 setup (prepare a fresh project for testing; default: post_create),
                 runtime_test (the runtime's own tests, run in a copy of it),
                 env (environment for those, `{cache}` = a per-language cache dir)
    [example]    source (file with the example implementation), target (the
                 example contract's `target`)
    [files]      output path -> template path, relative to the language folder

Paths and strings may use {package} (snake_case), {kebab}, {pascal}, {camel}.
"""

from __future__ import annotations

import json
import posixpath
import re
import tomllib
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Any

LANGUAGES_DIR = Path(__file__).parent / "templates" / "languages"
BASE_IMAGE = "mcr.microsoft.com/devcontainers/python:1-3.12-bookworm"
SCHEMA_PATH = ".sdd/spec.schema.json"


@dataclass(frozen=True)
class Language:
    name: str
    title: str
    rank: int
    detect: tuple[str, ...]
    files: dict[str, str]
    example_source: str
    example_target: str
    test_command: str
    check_commands: tuple[str, ...] = ()
    runtime: str | None = None
    runtime_test: str | None = None
    setup_command: str | None = None
    command_env: dict[str, str] = field(default_factory=dict)
    vendor_dir: str = "vendor/sdd"
    toolchain_command: str | None = None
    toolchain_env: dict[str, str] = field(default_factory=dict)
    toolchain_path: tuple[str, ...] = ()
    post_create: str | None = None
    extensions: tuple[str, ...] = ()
    settings: dict[str, Any] = field(default_factory=dict)

    @property
    def folder(self) -> Path:
        return LANGUAGES_DIR / self.name

    @property
    def installer(self) -> Path | None:
        path = self.folder / "install-toolchain.sh"
        return path if path.is_file() else None

    @property
    def guide(self) -> str:
        return (self.folder / "guide.md").read_text(encoding="utf-8")

    def template(self, rel: str) -> str:
        """Template name for render_template (relative to the templates folder)."""
        return posixpath.normpath(f"languages/{self.name}/{rel}")

    def detect_score(self, project: Path) -> int:
        if all(any(project.glob(pattern)) for pattern in self.detect):
            return len(self.detect)
        return 0

    def dockerfile(self) -> str:
        """The project's .devcontainer/Dockerfile."""
        return render_dockerfile([self], copy_from="")

    def devcontainer(self, name: str) -> str:
        install = f"pip install ./{self.vendor_dir} && sdd schema -o {SCHEMA_PATH}"
        config: dict[str, Any] = {"name": name, "build": {"dockerfile": "Dockerfile"}}
        config["postCreateCommand"] = (
            f"{install} && {self.post_create}" if self.post_create else install
        )
        config["customizations"] = {
            "vscode": {
                "extensions": [
                    *self.extensions,
                    "redhat.vscode-yaml",
                    "bierner.markdown-mermaid",
                ],
                "settings": {**self.settings, "yaml.schemas": {SCHEMA_PATH: "**/*.spec.yaml"}},
            }
        }
        return json.dumps(config, indent=2) + "\n"


def render_dockerfile(
    languages: list[Language], copy_from: str, packages: tuple[str, ...] = ()
) -> str:
    """A Dockerfile: the Python image plus the toolchains of `languages`.

    `copy_from` is the folder holding each language's installer, relative to the build
    context: "" for a project (installer next to the Dockerfile), or the path of the
    languages folder for sdd's own devcontainer (one installer per language).
    """
    titles = ", ".join(lang.title for lang in languages)
    lines = [
        "# Generated by sdd. The Python image runs the sdd CLI; the rest is the toolchain",
        f"# for {titles}.",
        f"FROM {BASE_IMAGE}",
        "",
    ]
    env = {k: v for lang in languages for k, v in lang.toolchain_env.items()}
    path = list(dict.fromkeys(p for lang in languages for p in lang.toolchain_path))
    if path:
        env["PATH"] = ":".join([*path, "$PATH"])
    if env:
        lines.append("ENV " + " \\\n    ".join(f"{k}={v}" for k, v in env.items()))
        lines.append("")
    # The base image lists a Yarn apt source whose signing key has expired, which breaks
    # `apt-get update`. `sdd test` sees side effects with strace.
    lines.append("RUN rm -f /etc/apt/sources.list.d/yarn.list \\")
    lines.append("    && apt-get update \\")
    lines.append(
        f"    && apt-get install -y --no-install-recommends {' '.join(['strace', *packages])} \\"
    )
    lines.append("    && rm -rf /var/lib/apt/lists/*")
    installed: set[bytes] = set()
    for lang in languages:
        if lang.installer is None or lang.installer.read_bytes() in installed:
            continue  # languages sharing a toolchain (TypeScript, Kotlin, C) install it once
        installed.add(lang.installer.read_bytes())
        source = (
            f"{copy_from}{lang.name}/install-toolchain.sh" if copy_from else "install-toolchain.sh"
        )
        target = f"/tmp/sdd-install/{lang.name}.sh"
        lines.append(f"COPY {source} {target}")
        lines.append(f"RUN bash {target} && rm {target}")
    return "\n".join(lines) + "\n"


def _load(folder: Path) -> Language:
    data = tomllib.loads((folder / "language.toml").read_text(encoding="utf-8"))
    toolchain = data.get("toolchain", {})
    devcontainer = data.get("devcontainer", {})
    commands = data["commands"]
    return Language(
        name=folder.name,
        title=data["title"],
        rank=data["rank"],
        detect=tuple(data.get("detect", [])),
        files=dict(data["files"]),
        example_source=data["example"]["source"],
        example_target=data["example"]["target"],
        test_command=commands["test"],
        check_commands=tuple(commands.get("check", [])),
        runtime=data.get("runtime"),
        runtime_test=commands.get("runtime_test"),
        setup_command=commands.get("setup", devcontainer.get("post_create")),
        command_env=dict(commands.get("env", {})),
        vendor_dir=data.get("vendor_dir", "vendor/sdd"),
        toolchain_command=toolchain.get("command"),
        toolchain_env=dict(toolchain.get("env", {})),
        toolchain_path=tuple(toolchain.get("path", [])),
        post_create=devcontainer.get("post_create"),
        extensions=tuple(devcontainer.get("extensions", [])),
        settings=dict(devcontainer.get("settings", {})),
    )


@cache
def languages() -> dict[str, Language]:
    """All languages, most popular first."""
    found = [_load(p.parent) for p in LANGUAGES_DIR.glob("*/language.toml")]
    return {lang.name: lang for lang in sorted(found, key=lambda lang: (lang.rank, lang.name))}


def get(name: str) -> Language:
    try:
        return languages()[name]
    except KeyError:
        raise ValueError(
            f"unsupported language '{name}' (choose from {', '.join(languages())})"
        ) from None


def detect(project: Path) -> Language | None:
    scored = [(lang.detect_score(project), lang) for lang in languages().values()]
    best = max(scored, key=lambda pair: pair[0], default=(0, None))
    return best[1] if best[0] else None


def name_forms(name: str) -> dict[str, str]:
    """The project name in the forms templates need."""
    words = [w.lower() for w in re.findall(r"[0-9a-zA-Z]+", name)]
    package = "_".join(words)
    if not words or not package.isidentifier():
        raise ValueError(f"cannot make a package name from '{name}'; pass --name")
    pascal = "".join(w.capitalize() for w in words)
    return {
        "package": package,
        "kebab": "-".join(words),
        "pascal": pascal,
        "camel": pascal[0].lower() + pascal[1:],
    }


def dev_dockerfile() -> str:
    """sdd's own devcontainer image: every toolchain, so every runtime can be tested.

    Regenerate with `python -m sdd.languages > .devcontainer/Dockerfile`.
    """
    return render_dockerfile(
        list(languages().values()),
        copy_from="src/sdd/templates/languages/",
        packages=("postgresql", "redis-server"),  # for the tests of `sdd test`
    )


if __name__ == "__main__":
    print(dev_dockerfile(), end="")
