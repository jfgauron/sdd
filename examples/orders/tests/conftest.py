import bindings  # noqa: F401  (registers the spec bindings)
import pytest
from orders.adapters import service_from_environment


@pytest.fixture
def shop(tmp_path):
    """The real service and its database, in the directory of the test."""
    return service_from_environment(tmp_path)


@pytest.fixture
def place_order(sdd_contract, shop, tmp_path):
    return sdd_contract("place_order", shop[0].place_order, directory=tmp_path)


@pytest.fixture
def cancel_order(sdd_contract, shop, tmp_path):
    return sdd_contract("cancel_order", shop[0].cancel_order, directory=tmp_path)
