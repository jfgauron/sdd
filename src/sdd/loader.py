"""Find, read and validate spec files."""

from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from .contracts import KINDS
from .model import Spec
from .reading import DuplicateKey, read_json, read_yaml

SPEC_SUFFIXES = (".spec.yaml", ".spec.yml")


class SpecError(Exception):
    """A spec file could not be read or is invalid."""

    def __init__(self, path: Path, message: str) -> None:
        self.path = path
        self.message = message
        super().__init__(f"{path}: {message}")


def discover(paths: Iterable[Path]) -> list[Path]:
    """Expand directories into the spec files (*.spec.yaml) they contain."""
    found: list[Path] = []
    for path in paths:
        path = Path(path)
        if path.is_dir():
            found.extend(sorted(p for p in path.rglob("*") if p.name.endswith(SPEC_SUFFIXES)))
        elif path.is_file():
            found.append(path)
        else:
            raise SpecError(path, "no such file or directory")
    return found


def load_spec(path: Path) -> Spec:
    """Read a spec file, resolve its file $refs, and validate it."""
    path = Path(path)
    data = _read(path)
    if not isinstance(data, dict):
        raise SpecError(path, "a spec file must contain a YAML mapping")
    data = _resolve_refs(data, path.parent, frozenset({path.resolve()}))
    try:
        spec = Spec.model_validate(data)
    except ValidationError as exc:
        raise SpecError(path, "invalid spec\n" + _format(exc)) from exc
    for name, contract in spec.contracts.items():
        if contract.kind == "grpc" and not (path.parent / contract.proto).is_file():
            raise SpecError(path, f"contracts.{name}.proto: no file {contract.proto}")
    return spec


def _read(path: Path) -> Any:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise SpecError(path, f"cannot read file: {exc.strerror}") from exc
    try:
        return read_json(text) if path.suffix == ".json" else read_yaml(text)
    except DuplicateKey as exc:
        raise SpecError(path, str(exc)) from exc
    except (json.JSONDecodeError, yaml.YAMLError) as exc:
        raise SpecError(path, f"cannot parse file: {exc}") from exc


def _resolve_refs(node: Any, base_dir: Path, seen: frozenset[Path]) -> Any:
    """Inline {"$ref": "relative/file"} nodes. Internal refs ("#/...") are left alone."""
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str) and not ref.startswith("#") and len(node) == 1:
            target = (base_dir / ref).resolve()
            if target in seen:
                raise SpecError(target, "circular $ref")
            return _resolve_refs(_read(target), target.parent, seen | {target})
        return {key: _resolve_refs(value, base_dir, seen) for key, value in node.items()}
    if isinstance(node, list):
        return [_resolve_refs(item, base_dir, seen) for item in node]
    return node


def _format(exc: ValidationError) -> str:
    lines = []
    for err in exc.errors():
        location = ".".join(str(part) for part in err["loc"]) or "<root>"
        message = err["msg"]
        if err["type"].startswith("union_tag"):
            kinds = "\n".join(f"      {kind}: {who}" for kind, who in KINDS.items())
            message = f"`kind` must say who uses the contract, and how:\n{kinds}"
        lines.append(f"  {location}: {message}")
    return "\n".join(lines)
