"""What the format accepts for each kind of contract."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from sdd.cli import main
from sdd.contracts import KINDS, input_schema
from sdd.loader import load_spec
from sdd.model import Spec
from sdd.render import render_markdown


def spec_with(contract, **more):
    contracts = {"it": {"description": "d", **contract}}
    return Spec.model_validate(
        {"feature": "x", "title": "X", "summary": "s", "contracts": contracts, **more}
    )


CLI = {"kind": "cli", "command": "x", "outcomes": {0: {}}}
HTTP = {"kind": "http", "endpoint": "GET /a/{id}", "path": {"id": {}}, "outcomes": {200: {}}}
GRAPHQL = {"kind": "graphql", "document": "{ a }", "outcomes": {"data": {}}}
GRPC = {"kind": "grpc", "proto": "a.proto", "method": "a.A/B", "outcomes": {"OK": {}}}
EVENT = {"kind": "event", "channel": "c", "direction": "consumed", "payload": {}}
FILE = {"kind": "file", "path": "f", "direction": "read", "format": "json", "content": {}}


@pytest.mark.parametrize("contract", [CLI, HTTP, GRAPHQL, GRPC, EVENT, FILE])
def test_the_smallest_contract_of_each_kind(contract):
    spec = spec_with(contract)
    input_schema(spec.contracts["it"])
    assert "### `it`" in render_markdown(spec)


@pytest.mark.parametrize(
    ("contract", "told"),
    [
        ({}, "kind"),
        ({**CLI, "outcomes": {}}, "at least 1"),
        ({**CLI, "outcomes": {256: {}}}, "less than or equal to 255"),
        ({**CLI, "options": {"name": {}}}, "must look like"),
        ({**CLI, "options": {"--n": {"type": "strin"}}}, "options.--n is not valid JSON Schema"),
        ({**CLI, "arguments": {"stdin": {}}}, "cannot be the name of an argument"),
        ({**CLI, "outcomes": {0: {"stdout": {"pattern": "("}}}}, "not a regular expression"),
        ({**CLI, "target": "a:b"}, "Extra inputs"),
        ({**HTTP, "path": {}}, "the endpoint has ['id']"),
        ({**HTTP, "endpoint": "FETCH /"}, "String should match"),
        ({**GRAPHQL, "document": "subscription { a }"}, "subscriptions are not supported"),
        ({**GRAPHQL, "document": "hello"}, "must be a GraphQL query or mutation"),
        ({**GRPC, "outcomes": {"GONE": {}}}, "Input should be"),
        ({**EVENT, "outcomes": {"rejected": {}}}, "needs the outcome `accepted`"),
        (
            {**EVENT, "direction": "published", "outcomes": {"accepted": {}}},
            "only for what the feature reads",
        ),
        ({**FILE, "path": "../f"}, "cannot contain"),
        ({**FILE, "path": "{day}"}, "the path has ['day']"),
    ],
)
def test_refused_contracts(contract, told):
    with pytest.raises(ValidationError) as caught:
        spec_with(contract)
    assert told in str(caught.value)


def test_an_error_belongs_to_the_outcome_of_its_status():
    errors = {"ERR-001": {"title": "t", "code": "C", "when": "w", "http_status": 404}}
    with pytest.raises(ValidationError, match="whose http_status is 404"):
        spec_with({**HTTP, "outcomes": {409: {"errors": ["ERR-001"]}}}, errors=errors)
    with pytest.raises(ValidationError, match="undefined error ERR-001"):
        spec_with({**HTTP, "outcomes": {409: {"errors": ["ERR-001"]}}})


def test_roles_apply_to_requests_and_to_named_contracts():
    authz = {"security": {"authz": {"user": []}}}
    assert spec_with(HTTP, **authz).role_contracts() == ["it"]
    assert spec_with(CLI, **authz).role_contracts() == []
    assert spec_with(CLI, security={"authz": {"user": ["it"]}}).role_contracts() == ["it"]


@pytest.mark.parametrize("kind", KINDS)
def test_new_starts_a_spec_of_each_kind(kind, tmp_path):
    assert main(["new", "demo-thing", "--kind", kind, "-d", str(tmp_path)]) == 0
    spec = load_spec(tmp_path / "demo_thing.spec.yaml")
    assert spec.contracts["do_something"].kind == kind
