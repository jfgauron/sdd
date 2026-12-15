from __future__ import annotations

import pytest
from conftest import EXAMPLE_SPEC

from sdd import load_spec, render_markdown


@pytest.fixture(scope="module")
def markdown() -> str:
    return render_markdown(load_spec(EXAMPLE_SPEC), source="order_placement.spec.yaml")


@pytest.mark.parametrize(
    "heading",
    [
        "# Order placement",
        "## Functional requirements",
        "## Contracts",
        "## Business rules",
        "## State machines",
        "## Error catalog",
        "## Security",
        "## Performance budgets",
    ],
)
def test_sections_are_present(markdown, heading):
    assert f"\n{heading}\n" in f"\n{markdown}"


def test_requirements_render_with_scenarios(markdown):
    assert "### FR-001: Place an order for in-stock items" in markdown
    assert "- **Given** a customer whose cart holds 2 units" in markdown
    assert "- **And** 2 units are reserved in inventory" in markdown


def test_side_effects(markdown):
    assert "| Persistence | `orders`: +1 row |" in markdown
    assert "| Event | `OrderPlaced` emitted once |" in markdown
    assert (
        "| External call | `inventory.reserve` called at least once (once per order line) |"
        in markdown
    )
    assert "None. This requirement must not write to storage" in markdown


def test_contract_fields_are_flattened(markdown):
    assert "`shipping_address.country`" in markdown
    assert "`lines[].quantity`" in markdown
    assert "matches `^[A-Z]{2}$`" in markdown


def test_decision_table(markdown):
    assert "| line_count | total_cents | → outcome | → status | → error |" in markdown
    assert "| 1 | 100001 | accepted | awaiting_approval | — |" in markdown


def test_state_machine_diagram(markdown):
    assert "```mermaid\nstateDiagram-v2\n" in markdown
    assert "    pending --> paid" in markdown
    assert "    shipped --> [*]" in markdown


def test_authz_matrix(markdown):
    assert "| support_agent | ❌ | ✅ |" in markdown


def test_output_is_tidy(markdown):
    assert "\n\n\n" not in markdown
    assert markdown.endswith("\n") and not markdown.endswith("\n\n")
