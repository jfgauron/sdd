"""`tests/wiring.yaml`: how the tests of a project reach its programs and its services.

It says which programs sdd starts, and what stands behind each service that they call. It
cannot say that a side effect is right: only a spec does.
"""

from __future__ import annotations

import fnmatch
import shlex
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from .reading import read_yaml

PLACES = ("tests/wiring.yaml", "wiring.yaml")


class WiringError(Exception):
    pass


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Program(_Model):
    """A server that sdd starts for each test that uses it."""

    start: str
    """The command. `{port}` is a free port, and `{directory}` the directory it runs in."""
    contracts: list[str] = Field(default_factory=list)
    """What it serves. Not needed when the project has only one program."""
    environment: dict[str, str] = Field(default_factory=dict)
    settle: float = Field(default=0.5, ge=0)
    """How many seconds without activity show that it finished what it does after an answer."""
    timeout: float = Field(default=60, gt=0)
    """Seconds to start."""


class HttpOperation(_Model):
    request: str = Field(pattern=r"^[A-Z]+ /\S*$")
    """`POST /charges/{id}`"""
    answer: dict[str, Any] = Field(default_factory=dict)
    """status (default 200), headers, body; or `disconnect: true`, to end without an answer"""


class GrpcOperation(_Model):
    method: str = Field(pattern=r"^[\w.]+/\w+$")
    """`billing.v1.Billing/Charge`"""
    answer: dict[str, Any] = Field(default_factory=dict)
    """response, or status and message for an error; metadata"""


class Service(_Model):
    """Something outside the program: exactly one of fake, real and program."""

    fake: Literal["http", "grpc", "smtp"] | None = None
    """sdd runs it and gives the answers."""
    real: Literal["sqlite", "postgres", "redis", "other"] | None = None
    """The tests use the real thing, and sdd reads what changed in it."""
    program: str | None = None
    """A program that works outside the one that starts it, such as `docker`."""

    env: str | dict[str, str] = Field(default_factory=dict)
    """The variable that gets its address, or variables with `{address}`, `{host}`, `{port}`."""
    operations: dict[str, Any] | list[str] = Field(default_factory=dict)
    proto: str | None = None
    """grpc: the .proto file, from the directory of wiring.yaml."""
    path: str | None = None
    """sqlite: the file, from the directory of the program."""
    url: str | None = None
    """postgres: a server that runs already, where sdd can make databases. Without it, sdd
    starts one."""
    start: str | None = None
    """other: the command that starts it, with `{port}` and `{directory}`, from the directory
    of wiring.yaml. fake http: a program that gives the answers; sdd still records."""
    read: str | None = None
    """other: a command that prints what is in it, as JSON: `db`, `events` and `cache`."""
    schema_file: str | None = Field(default=None, alias="schema")
    """postgres: a file with SQL, from the directory of wiring.yaml."""

    @model_validator(mode="after")
    def _check(self) -> Service:
        kinds = [k for k in (self.fake, self.real, self.program) if k is not None]
        if len(kinds) != 1:
            raise ValueError("give one of fake, real and program")
        kind = "program" if self.program else kinds[0]
        allowed = {
            "http": {"operations", "start"},
            "grpc": {"operations", "proto"},
            "smtp": set(),
            "sqlite": {"path"},
            "postgres": {"url", "schema_file"},
            "redis": set(),
            "other": {"start", "read"},
            "program": {"operations"},
        }[kind]
        for name in self.model_fields_set - {"fake", "real", "program", "env"} - allowed:
            raise ValueError(f"`{name.removesuffix('_file')}` means nothing for {kind}")
        needed = {"grpc": ["proto"], "sqlite": ["path"], "other": ["start", "read"]}.get(kind, [])
        for name in needed:
            if getattr(self, name) is None:
                raise ValueError(f"{kind} needs `{name}`")
        if kind in ("http", "grpc"):
            if not isinstance(self.operations, dict):
                raise ValueError("operations: give a name and a request for each")
            model = HttpOperation if kind == "http" else GrpcOperation
            self.operations = {k: model.model_validate(v) for k, v in self.operations.items()}
        if kind == "program":
            named = self.operations
            self.operations = (
                {name: shlex.split(str(words)) for name, words in named.items()}
                if isinstance(named, dict)
                else {name: name.split() for name in named}
            )
        return self

    def operation_of(self, words: tuple[str, ...]) -> str | None:
        """The operation in the arguments of a program: the first one that they have."""
        if not self.operations:
            return next((word for word in words if not word.startswith("-")), None) or "run"
        found = [
            (at, -len(wanted), name)
            for name, wanted in self.operations.items()
            for at in range(len(words) - len(wanted) + 1)
            if all(map(fnmatch.fnmatchcase, words[at : at + len(wanted)], wanted))
        ]
        return min(found)[2] if found else None

    def variables(self, address: str, host: str = "", port: int | str = "") -> dict[str, str]:
        if isinstance(self.env, str):
            return {self.env: address}
        values = {"{address}": address, "{host}": host, "{port}": str(port)}
        result = {}
        for name, text in self.env.items():
            for mark, value in values.items():
                text = text.replace(mark, value)
            result[name] = text
        return result


class Wiring(_Model):
    programs: dict[str, Program] = Field(default_factory=dict)
    services: dict[str, Service] = Field(default_factory=dict)
    directory: Path = Field(default=Path("."), exclude=True)
    """Where wiring.yaml is."""

    def program_for(self, contract: str) -> tuple[str, Program] | None:
        """The program that serves a contract, given as feature:name."""
        name = contract.rpartition(":")[2]
        for key, program in self.programs.items():
            if name in program.contracts or contract in program.contracts:
                return key, program
        if len(self.programs) == 1:
            [(key, program)] = self.programs.items()
            return None if program.contracts else (key, program)
        return None


def load_wiring(path: Path) -> Wiring:
    try:
        data = read_yaml(path.read_text(encoding="utf-8")) or {}
        if isinstance(data, dict) and "directory" in data:
            raise WiringError(f"{path}: directory: unknown")
        wiring = Wiring.model_validate(data)
    except (OSError, yaml.YAMLError) as exc:
        raise WiringError(f"{path}: {exc}") from exc
    except ValidationError as exc:
        lines = [f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()]
        raise WiringError(f"{path}:\n  " + "\n  ".join(lines)) from exc
    wiring.directory = path.resolve().parent
    return wiring


def find_wiring(project: Path) -> Wiring:
    """The wiring of a project; an empty one when it has no file.

    `project` can be a directory in it: test runners start in the directory of the tests.
    """
    project = project.resolve()
    for directory in (project, *project.parents):
        for place in PLACES:
            if (directory / place).is_file():
                return load_wiring(directory / place)
        if (directory / ".git").exists():
            break
    return Wiring(directory=project)
