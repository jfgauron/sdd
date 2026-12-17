from __future__ import annotations

from pathlib import Path

import pytest

pytest_plugins = ["pytester"]

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE_PROJECT = ROOT / "examples" / "orders"
EXAMPLE_DIR = ROOT / "examples" / "orders" / "spec"
EXAMPLE_SPEC = EXAMPLE_DIR / "order_placement.spec.yaml"


@pytest.fixture
def spec_data() -> dict:
    """The smallest interesting valid spec, as parsed YAML."""
    return {
        "spec_version": 1,
        "feature": "demo",
        "title": "Demo",
        "summary": "A demo feature.",
        "requirements": {
            "FR-001": {
                "title": "Do the thing",
                "description": "The thing gets done.",
                "contract": "do_thing",
                "scenarios": [{"given": "a thing", "when": "it is done", "then": "it is done"}],
                "errors": ["ERR-001"],
            }
        },
        "contracts": {
            "do_thing": {
                "description": "Does the thing.",
                "kind": "function",
                "input": {"type": "object"},
                "raises": ["ERR-001"],
            }
        },
        "errors": {
            "ERR-001": {"title": "Nope", "code": "NOPE", "when": "The thing cannot be done."}
        },
    }
