import bindings  # noqa: F401  (registers the spec bindings)
import pytest
from fakes import World, make_world


@pytest.fixture
def world(sdd_effects) -> World:
    """The service wired to in-memory fakes that report to the test's effects recorder."""
    return make_world(sdd_effects)
