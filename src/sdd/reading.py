"""Read YAML and JSON. A key that is there twice is an error.

The libraries keep the last value and say nothing: a second FR-001 would replace the first.
"""

from __future__ import annotations

import json
from typing import Any

import yaml


class DuplicateKey(yaml.YAMLError):
    """A mapping has the same key twice."""


class _Loader(yaml.SafeLoader):
    def compose_mapping_node(self, anchor: str | None) -> yaml.MappingNode:
        # Here a mapping has only the keys that were written in it, not those of `<<: *other`.
        node = super().compose_mapping_node(anchor)
        lines: dict[tuple[str, str], int] = {}
        for key, _ in node.value:
            if not isinstance(key, yaml.ScalarNode):
                continue
            name, line = (key.tag, key.value), key.start_mark.line + 1
            if name in lines:
                raise DuplicateKey(
                    f"`{key.value}` is there twice: on line {lines[name]} and on line {line}"
                )
            lines[name] = line
        return node


def read_yaml(text: str) -> Any:
    return yaml.load(text, Loader=_Loader)


def read_json(text: str) -> Any:
    return json.loads(text, object_pairs_hook=_unique)


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    found: dict[str, Any] = {}
    for key, value in pairs:
        if key in found:
            raise DuplicateKey(f"`{key}` is there twice")
        found[key] = value
    return found
