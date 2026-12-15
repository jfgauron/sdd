"""Cut a spec down to what one task needs.

`slice_spec(spec, ["FR-003"])` keeps FR-003 and everything it references: its
contract, rules, state machines and errors, plus the authorization and performance
entries for that contract. The result is itself a valid spec, small enough to give
to a model with a short context window.

Asking for a contract also brings in every requirement that uses it, because
implementing a contract means satisfying those requirements. Asking for a
requirement does not pull in its sibling requirements.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

import yaml

from .model import Spec


def slice_spec(spec: Spec, ids: Iterable[str]) -> Spec:
    requirements: set[str] = set()
    contracts: set[str] = set()
    rules: set[str] = set()
    states: set[str] = set()
    errors: set[str] = set()

    for item in ids:
        if item in spec.requirements:
            requirements.add(item)
        elif item in spec.contracts:
            contracts.add(item)
            requirements |= {rid for rid, r in spec.requirements.items() if r.contract == item}
        elif item in spec.rules:
            rules.add(item)
        elif item in spec.states:
            states.add(item)
        elif item in spec.errors:
            errors.add(item)
        else:
            raise KeyError(item)

    for rid in requirements:
        req = spec.requirements[rid]
        if req.contract:
            contracts.add(req.contract)
        rules |= set(req.rules)
        states |= set(req.states)
        errors |= set(req.errors)
    for name in contracts:
        errors |= set(spec.contracts[name].raises)
    for rid in rules:
        errors |= {
            str(row["error"])
            for row in spec.rules[rid].decision_table
            if row.get("error") is not None
        }
    if spec.security.denied_error:
        errors.add(spec.security.denied_error)

    authz = {
        role: [c for c in allowed if c in contracts]
        for role, allowed in spec.security.authz.items()
    }
    security = spec.security.model_copy(update={"authz": {r: a for r, a in authz.items() if a}})

    def keep(section: dict[str, Any], wanted: set[str]) -> dict[str, Any]:
        return {key: value for key, value in section.items() if key in wanted}

    return spec.model_copy(
        update={
            "requirements": keep(spec.requirements, requirements),
            "contracts": keep(spec.contracts, contracts),
            "rules": keep(spec.rules, rules),
            "states": keep(spec.states, states),
            "errors": keep(spec.errors, errors),
            "security": security,
            "performance": keep(spec.performance, contracts),
        }
    )


def known_ids(spec: Spec) -> list[str]:
    return [*spec.requirements, *spec.contracts, *spec.rules, *spec.states, *spec.errors]


_FLOW_MAX = 70  # short collections of scalars are written on one line


class _Dumper(yaml.SafeDumper):
    """Compact, readable YAML: block text, one-line short collections, indented lists."""

    def ignore_aliases(self, data: Any) -> bool:
        return True

    def increase_indent(self, flow: bool = False, indentless: bool = False) -> None:
        return super().increase_indent(flow, False)


def _is_short_scalar(value: Any) -> bool:
    return (
        value is None
        or isinstance(value, int | float | bool)
        or (isinstance(value, str) and "\n" not in value)
    )


def _represent_str(dumper: yaml.SafeDumper, value: str) -> yaml.ScalarNode:
    style = "|" if "\n" in value else None
    return dumper.represent_scalar("tag:yaml.org,2002:str", value, style=style)


def _represent_list(dumper: yaml.SafeDumper, value: list[Any]) -> yaml.SequenceNode:
    flow = (
        bool(value)
        and all(_is_short_scalar(v) for v in value)
        and len(", ".join(map(str, value))) <= _FLOW_MAX
    )
    return dumper.represent_sequence("tag:yaml.org,2002:seq", value, flow_style=flow)


def _represent_dict(dumper: yaml.SafeDumper, value: dict[str, Any]) -> yaml.MappingNode:
    flow = (
        bool(value)
        and all(_is_short_scalar(v) for v in value.values())
        and len(", ".join(f"{k}: {v}" for k, v in value.items())) <= _FLOW_MAX
    )
    return dumper.represent_mapping("tag:yaml.org,2002:map", value, flow_style=flow)


_Dumper.add_representer(str, _represent_str)
_Dumper.add_representer(list, _represent_list)
_Dumper.add_representer(dict, _represent_dict)


def _whole_floats_to_int(node: Any) -> Any:
    if isinstance(node, float) and node.is_integer():
        return int(node)
    if isinstance(node, dict):
        return {key: _whole_floats_to_int(value) for key, value in node.items()}
    if isinstance(node, list):
        return [_whole_floats_to_int(item) for item in node]
    return node


def to_yaml(spec: Spec) -> str:
    """Dump a spec as YAML in the spec format, leaving out default values."""
    data = spec.model_dump(mode="json", exclude_defaults=True)
    data = _whole_floats_to_int({"spec_version": spec.spec_version, **data})
    return yaml.dump(data, Dumper=_Dumper, sort_keys=False, allow_unicode=True, width=100)
