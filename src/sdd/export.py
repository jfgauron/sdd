"""`sdd export`: specs as one canonical JSON document, for language runtimes.

The Python package is the core of sdd: it parses, resolves $refs and validates specs.
Runtimes for other languages (e.g. the Rust crate) do not re-implement that: they run
`sdd export` and read this document. Bump IR_VERSION on any incompatible change.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from .contracts import input_schema, mode, outcome_names
from .index import SpecIndex
from .loader import SpecError, discover, load_spec
from .model import Spec

IR_VERSION = 4
# 2: side_effects.events are objects {name, count}; event and external call counts are
#    a number, or null for "at least once" (the spec's "any").
# 3: every contract has one common form, whatever its kind: {description, kind, mode, target,
#    input, output, raises, outcomes, roles}. mode says how a test uses it (contracts.mode);
#    outcomes are the names that coverage needs; roles says if authz applies to it.
# 4: no more `observe`: `sdd test` sees side effects and compares them (session.py). A runtime
#    only needs to know if a requirement has `side_effects`.


def export_ir(paths: Iterable[Path]) -> dict[str, Any]:
    files = discover(paths)
    if not files:
        raise SpecError(Path(" ".join(map(str, paths))), "no spec files found (*.spec.yaml)")
    specs = [(path, load_spec(path)) for path in files]
    SpecIndex(specs)  # rejects duplicate features
    return {
        "sdd_ir": IR_VERSION,
        "specs": [{"source": path.as_posix(), "spec": _ir_spec(spec)} for path, spec in specs],
    }


def _ir_count(count: int | str) -> int | None:
    return None if count == "any" else int(count)


def _ir_contract(contract: Any) -> dict[str, Any]:
    return {
        "description": contract.description,
        "kind": contract.kind,
        "mode": mode(contract),
        "target": getattr(contract, "target", None),
        "input": input_schema(contract),
        "output": getattr(contract, "output", None),
        "raises": list(contract.raises),
        "outcomes": outcome_names(contract),
    }


def _ir_spec(spec: Spec) -> dict[str, Any]:
    """The spec as JSON, with side effects in one canonical form."""
    data = spec.model_dump(mode="json")
    data["contracts"] = {
        name: {**_ir_contract(c), "roles": name in spec.role_contracts()}
        for name, c in spec.contracts.items()
    }
    for rid, requirement in spec.requirements.items():
        effects = requirement.side_effects
        if effects is None:
            continue
        out = data["requirements"][rid]["side_effects"]
        out["events"] = [
            {"name": e.name, "count": _ir_count(e.count)} for e in effects.expected_events()
        ]
        for call in out["external_calls"]:
            call["count"] = _ir_count(call["count"])
        out["files"] = effects.files.globs()
    return data


def export_text(paths: Iterable[Path]) -> str:
    return json.dumps(export_ir(paths), indent=2, ensure_ascii=False) + "\n"
