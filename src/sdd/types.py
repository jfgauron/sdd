"""The small types that every part of the spec format uses."""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import BeforeValidator, Field, StringConstraints, WithJsonSchema

RequirementId = Annotated[str, StringConstraints(pattern=r"^FR-\d{3}$")]
RuleId = Annotated[str, StringConstraints(pattern=r"^BR-\d{3}$")]
ErrorId = Annotated[str, StringConstraints(pattern=r"^ERR-\d{3}$")]
Name = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]*$")]
FeatureSlug = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9-]*$")]
ErrorCode = Annotated[str, StringConstraints(pattern=r"^[A-Z][A-Z0-9_]*$")]


def _as_list(value: Any) -> Any:
    return [value] if isinstance(value, str) else value


# A list of strings that may also be written as a single string in YAML.
StringList = Annotated[
    list[str],
    BeforeValidator(_as_list),
    Field(min_length=1),
    WithJsonSchema(
        {
            "anyOf": [
                {"type": "string"},
                {"type": "array", "items": {"type": "string"}, "minItems": 1},
            ]
        }
    ),
]
