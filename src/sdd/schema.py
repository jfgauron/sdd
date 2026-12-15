"""Export the spec format as JSON Schema (for editor autocomplete and validation)."""

from __future__ import annotations

import json
from typing import Any

from .model import Spec


def spec_json_schema() -> dict[str, Any]:
    return {"$schema": "https://json-schema.org/draft/2020-12/schema", **Spec.model_json_schema()}


def spec_json_schema_text() -> str:
    return json.dumps(spec_json_schema(), indent=2, ensure_ascii=False) + "\n"
