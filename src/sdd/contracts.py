"""Contracts: how the users of a feature reach it.

Each kind describes one sort of interface in its own terms. A `function` is called by other
code. Every other kind is used from outside the program (a terminal, the network, a broker, a
file), and lists its `outcomes`: everything its user can get back.
"""

from __future__ import annotations

import re
import shlex
from typing import Annotated, Any, Literal

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from .types import ErrorId, StringList

Schema = dict[str, Any]
Parameters = dict[str, Schema]
PARAMETERS = "Name -> JSON Schema of the value, plus `required: true` when the user must give it."
POINTER = r"^(/[^/]*)+$"


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


def check_schema(label: str, schema: Any) -> None:
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError as exc:
        where = "/".join(map(str, exc.path)) or "<root>"
        raise ValueError(f"{label} is not valid JSON Schema at {where}: {exc.message}") from None


def split_parameter(schema: Schema) -> tuple[Schema, bool]:
    """A parameter's JSON Schema, and whether the parameter is required."""
    rest = {key: value for key, value in schema.items() if key != "required"}
    required = schema.get("required", False)
    if isinstance(required, bool):
        return rest, required
    return schema, False  # `required: [a, b]` belongs to the schema of an object


def _check_parameters(label: str, parameters: Parameters) -> None:
    for name, schema in parameters.items():
        check_schema(f"{label}.{name}", split_parameter(schema)[0])


# --- outcomes -------------------------------------------------------------------


class TextRule(_Model):
    """What a text output must be. Every given field must hold."""

    equals: str | None = Field(default=None, description="The exact text.")
    contains: StringList | None = Field(default=None, description="Texts that it must contain.")
    pattern: str | None = Field(
        default=None, description="A regular expression found in it (^ and $ match at each line)."
    )
    is_json: Schema | None = Field(
        default=None, description="It is one JSON document, with this JSON Schema."
    )

    @model_validator(mode="after")
    def _check(self) -> TextRule:
        if self.equals is self.contains is self.pattern is self.is_json is None:
            raise ValueError("needs one of equals, contains, pattern, is_json")
        if self.pattern is not None:
            try:
                re.compile(self.pattern)
            except re.error as exc:
                raise ValueError(f"pattern is not a regular expression: {exc}") from None
        if self.is_json is not None:
            check_schema("is_json", self.is_json)
        return self


Text = Literal["empty", "any"] | TextRule


class _Outcome(_Model):
    description: str | None = None
    errors: list[ErrorId] = Field(
        default_factory=list, description="The catalog errors that end in this outcome."
    )
    invalid_input: bool = Field(
        default=False,
        description="This outcome answers input that the contract does not allow.",
    )


class CliOutcome(_Outcome):
    stdout: Text = "any"
    stderr: Text = "any"


class HttpOutcome(_Outcome):
    headers: Parameters = Field(default_factory=dict, description=PARAMETERS)
    body: Schema | None = Field(
        default=None, description="JSON Schema of the body: the JSON value, or a string for text."
    )

    @model_validator(mode="after")
    def _check(self) -> HttpOutcome:
        _check_parameters("headers", self.headers)
        if self.body is not None:
            check_schema("body", self.body)
        return self


class GraphqlOutcome(_Outcome):
    data: Schema | None = Field(default=None, description="JSON Schema of `data`.")

    @model_validator(mode="after")
    def _check(self) -> GraphqlOutcome:
        if self.data is not None:
            check_schema("data", self.data)
        return self


class GrpcOutcome(_Outcome):
    response: Schema | None = Field(
        default=None,
        description="JSON Schema of the response message (of each one, for a stream), in "
        "protobuf's JSON form with the field names of the .proto file.",
    )

    @model_validator(mode="after")
    def _check(self) -> GrpcOutcome:
        if self.response is not None:
            check_schema("response", self.response)
        return self


class Outcome(_Outcome):
    """What becomes of a message or a file that the feature reads."""


# --- contracts ------------------------------------------------------------------


class _Contract(_Model):
    description: str


class FunctionContract(_Contract):
    """A function that other code calls: the public API of a library, or an internal part."""

    kind: Literal["function"]
    target: str | None = Field(
        default=None, description="Where it lives, e.g. 'orders.service:place_order'."
    )
    input: Schema = Field(description="JSON Schema, inline or {$ref: relative/path.json}.")
    output: Schema | None = Field(default=None, description="JSON Schema, inline or $ref.")
    raises: list[ErrorId] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check_schemas(self) -> FunctionContract:
        check_schema("input", self.input)
        if self.output is not None:
            check_schema("output", self.output)
        return self


class _Interface(_Contract):
    """A contract whose user is outside the program."""

    @property
    def results(self) -> dict[str, _Outcome]:
        """The outcomes, by their names as text."""
        return {str(key): value for key, value in self.outcomes.items()}  # type: ignore[attr-defined]

    @property
    def raises(self) -> list[str]:
        """The catalog errors of every outcome."""
        return list(dict.fromkeys(e for o in self.results.values() for e in o.errors))


class _Answering(_Interface):
    error_code: str | None = Field(
        default=None,
        pattern=POINTER,
        description="Where an answer holds the `code` of the catalog error, as a JSON pointer "
        "into the answer, e.g. /body/code. Tests then tell the errors of one outcome apart.",
    )


CLI_PARTS = ("stdin", "typed", "environment")
"""What a test can give a command, besides its arguments and options."""


class CliContract(_Answering):
    """A command that a person or a script runs in a terminal."""

    kind: Literal["cli"]
    command: str = Field(
        min_length=1, description="The program and its fixed words, e.g. 'shelly init'."
    )
    arguments: Parameters = Field(
        default_factory=dict,
        description=f"Positional arguments, in order. {PARAMETERS} An array takes several words.",
    )
    options: Parameters = Field(
        default_factory=dict,
        description=f"Options, e.g. '--name'. {PARAMETERS} A boolean is a flag without a value; "
        "an array is an option given several times.",
    )
    environment: Parameters = Field(
        default_factory=dict, description=f"Environment variables it reads. {PARAMETERS}"
    )
    stdin: Schema | None = Field(
        default=None,
        description="JSON Schema of the text it reads from standard input: piped (`stdin` in a "
        "test), or typed by a person in a terminal (`typed`).",
    )
    outcomes: dict[Annotated[int, Field(ge=0, le=255)], CliOutcome] = Field(
        min_length=1, description="Exit code -> what the command gives with it."
    )

    @model_validator(mode="after")
    def _check(self) -> CliContract:
        try:
            words = shlex.split(self.command)
        except ValueError as exc:
            raise ValueError(f"command cannot be read: {exc}") from None
        if not words:
            raise ValueError("command is blank")
        for name in self.arguments:
            if name.startswith("-") or name in CLI_PARTS:
                raise ValueError(f"arguments: '{name}' cannot be the name of an argument")
        for name in self.options:
            if not re.fullmatch(r"-[^\s=-]|--[^\s=]+", name):
                raise ValueError(f"options: '{name}' must look like '-n' or '--name'")
        _check_parameters("arguments", self.arguments)
        _check_parameters("options", self.options)
        _check_parameters("environment", self.environment)
        if self.stdin is not None:
            check_schema("stdin", self.stdin)
        return self


class HttpContract(_Answering):
    """A request that another program or a browser sends over HTTP."""

    kind: Literal["http"]
    endpoint: Annotated[
        str, StringConstraints(pattern=r"^(GET|HEAD|POST|PUT|PATCH|DELETE|OPTIONS) /\S*$")
    ] = Field(description="Method and path, e.g. 'POST /orders/{order_id}/items'.")
    path: Parameters = Field(
        default_factory=dict, description="The {names} in the path -> JSON Schema."
    )
    query: Parameters = Field(default_factory=dict, description=PARAMETERS)
    headers: Parameters = Field(default_factory=dict, description=PARAMETERS)
    body: Schema | None = Field(default=None, description="JSON Schema of the request's body.")
    content_type: str = Field(
        default="application/json",
        description="How the body is sent: application/json, "
        "application/x-www-form-urlencoded, or another type for a text body.",
    )
    outcomes: dict[Annotated[int, Field(ge=200, le=599)], HttpOutcome] = Field(
        min_length=1, description="Status -> what the response holds."
    )

    @property
    def method(self) -> str:
        return self.endpoint.split(" ", 1)[0]

    @property
    def route(self) -> str:
        return self.endpoint.split(" ", 1)[1]

    @model_validator(mode="after")
    def _check(self) -> HttpContract:
        names = re.findall(r"{([^{}]+)}", self.route)
        if set(names) != set(self.path) or len(names) != len(set(names)):
            raise ValueError(
                f"path describes {sorted(self.path)}, but the endpoint has {sorted(names)}"
            )
        for label in ("path", "query", "headers"):
            _check_parameters(label, getattr(self, label))
        if self.body is not None:
            check_schema("body", self.body)
        return self


class GraphqlContract(_Answering):
    """A query or a mutation that another program sends to a GraphQL server."""

    kind: Literal["graphql"]
    endpoint: Annotated[str, StringConstraints(pattern=r"^/\S*$")] = Field(
        default="/graphql", description="The path of the GraphQL server."
    )
    document: str = Field(
        description="The GraphQL document, with one query or mutation. The server checks it."
    )
    variables: Parameters = Field(default_factory=dict, description=PARAMETERS)
    headers: Parameters = Field(default_factory=dict, description=PARAMETERS)
    outcomes: dict[Literal["data", "partial", "error"], GraphqlOutcome] = Field(
        min_length=1,
        description="data: no errors. partial: data and errors. error: errors without data.",
    )
    error_code: str | None = Field(
        default="/errors/0/extensions/code",
        pattern=POINTER,
        description="Where an answer holds the `code` of the catalog error, as a JSON pointer.",
    )

    @model_validator(mode="after")
    def _check(self) -> GraphqlContract:
        text = re.sub(r"#[^\n]*", "", self.document).strip()
        if re.match(r"subscription\b", text):
            raise ValueError("document: subscriptions are not supported; use a query or a mutation")
        if not re.match(r"(query|mutation|fragment)\b|{", text):
            raise ValueError("document must be a GraphQL query or mutation")
        _check_parameters("variables", self.variables)
        _check_parameters("headers", self.headers)
        return self


GrpcStatus = Literal[
    "OK",
    "CANCELLED",
    "UNKNOWN",
    "INVALID_ARGUMENT",
    "DEADLINE_EXCEEDED",
    "NOT_FOUND",
    "ALREADY_EXISTS",
    "PERMISSION_DENIED",
    "RESOURCE_EXHAUSTED",
    "FAILED_PRECONDITION",
    "ABORTED",
    "OUT_OF_RANGE",
    "UNIMPLEMENTED",
    "INTERNAL",
    "UNAVAILABLE",
    "DATA_LOSS",
    "UNAUTHENTICATED",
]


class GrpcContract(_Answering):
    """A method that another program calls on a gRPC server."""

    kind: Literal["grpc"]
    proto: str = Field(
        pattern=r"\.proto$", description="The .proto file, relative to the spec file."
    )
    proto_root: str = Field(
        default="",
        description="The directory that imports in the .proto file start from, relative to the "
        "spec file. Default: the directory of the .proto file.",
    )
    method: Annotated[str, StringConstraints(pattern=r"^[A-Za-z_][\w.]*/[A-Za-z_]\w*$")] = Field(
        description="Service and method, e.g. 'orders.v1.Orders/PlaceOrder'."
    )
    request: Schema | None = Field(
        default=None,
        description="JSON Schema of the request message (of each one, for a stream), for what "
        "the .proto file cannot say. In protobuf's JSON form.",
    )
    metadata: Parameters = Field(default_factory=dict, description=PARAMETERS)
    outcomes: dict[GrpcStatus, GrpcOutcome] = Field(
        min_length=1, description="Status -> what the call gives."
    )

    @model_validator(mode="after")
    def _check(self) -> GrpcContract:
        if self.request is not None:
            check_schema("request", self.request)
        _check_parameters("metadata", self.metadata)
        return self


class _Passing(_Interface):
    """A message or a file: the feature makes it, or reads it."""

    @field_validator("outcomes", check_fields=False)
    @classmethod
    def _accepted_is_there(cls, outcomes: dict[str, Outcome]) -> dict[str, Outcome]:
        if outcomes and "accepted" not in outcomes:
            raise ValueError("needs the outcome `accepted`")
        return outcomes

    def _check_direction(self, makes: bool, word: str) -> None:
        if makes and self.outcomes:  # type: ignore[attr-defined]
            raise ValueError(f"outcomes are only for what the feature reads, not `{word}`")


_READ = "When the feature reads it: accepted, and rejected with its errors."


class EventContract(_Passing):
    """A message on a broker, a queue or a webhook."""

    kind: Literal["event"]
    channel: str = Field(min_length=1, description="The topic, queue or event name.")
    direction: Literal["published", "consumed"] = Field(
        description="published: the feature sends it. consumed: the feature receives it."
    )
    headers: Parameters = Field(default_factory=dict, description=PARAMETERS)
    payload: Schema = Field(description="JSON Schema of the message.")
    outcomes: dict[Literal["accepted", "rejected"], Outcome] = Field(
        default_factory=dict, description=_READ
    )

    @model_validator(mode="after")
    def _check(self) -> EventContract:
        _check_parameters("headers", self.headers)
        check_schema("payload", self.payload)
        self._check_direction(self.direction == "published", "published")
        return self

    @property
    def results(self) -> dict[str, _Outcome]:
        if self.direction == "published":
            return {"published": Outcome()}
        return dict(self.outcomes) or {"accepted": Outcome()}


FileFormat = Literal["json", "jsonl", "yaml", "toml", "csv", "text"]


class FileContract(_Passing):
    """A file that a person or another program reads or writes."""

    kind: Literal["file"]
    path: str = Field(
        min_length=1,
        description="Relative to the project, or from '~/' or '/', e.g. 'reports/{date}.csv'.",
    )
    parameters: Parameters = Field(
        default_factory=dict, description="The {names} in the path -> JSON Schema."
    )
    direction: Literal["written", "read"] = Field(
        description="written: the feature writes it. read: the feature reads it."
    )
    format: FileFormat
    content: Schema = Field(
        description="JSON Schema of the content: a list of objects for csv (every value is "
        "text), a list for jsonl, a string for text."
    )
    outcomes: dict[Literal["accepted", "rejected"], Outcome] = Field(
        default_factory=dict, description=_READ
    )

    @model_validator(mode="after")
    def _check(self) -> FileContract:
        names = re.findall(r"{([^{}]+)}", self.path)
        if set(names) != set(self.parameters):
            raise ValueError(
                f"parameters describes {sorted(self.parameters)}, but the path has {sorted(names)}"
            )
        if ".." in self.path.split("/"):
            raise ValueError("path cannot contain '..'")
        _check_parameters("parameters", self.parameters)
        check_schema("content", self.content)
        self._check_direction(self.direction == "written", "written")
        return self

    @property
    def results(self) -> dict[str, _Outcome]:
        if self.direction == "written":
            return {"written": Outcome()}
        return dict(self.outcomes) or {"accepted": Outcome()}


Contract = Annotated[
    FunctionContract
    | CliContract
    | HttpContract
    | GraphqlContract
    | GrpcContract
    | EventContract
    | FileContract,
    Field(discriminator="kind"),
]
Interface = _Interface
KINDS = {
    "function": "other code calls it: the public API of a library, or an internal part",
    "cli": "a person or a script runs a command in a terminal",
    "http": "a browser or another program sends an HTTP request",
    "graphql": "another program sends a query or a mutation to a GraphQL server",
    "grpc": "another program calls a method of a gRPC server",
    "event": "a message goes through a broker, a queue or a webhook",
    "file": "a person or another program reads or writes a file",
}


# --- what tests need to know ----------------------------------------------------


def mode(contract: Any) -> str:
    """How a test uses a contract.

    call: the test calls the code, and the guard checks it. exchange: sdd uses the interface
    itself. deliver: sdd checks and delivers the input, then the test's code takes it in.
    """
    if contract.kind == "function":
        return "call"
    if getattr(contract, "direction", None) in ("consumed", "read"):
        return "deliver"
    return "exchange"


def outcome_names(contract: Any) -> list[str]:
    return [] if contract.kind == "function" else list(contract.results)


def input_schema(contract: Any) -> Schema:
    """One JSON Schema for everything the user of a contract gives."""
    if contract.kind == "function":
        return contract.input
    if contract.kind == "cli":
        given = {**contract.arguments, **contract.options}
        schema = _object(given)
        _add(schema, "environment", contract.environment)
        if contract.stdin is not None:
            schema["properties"] |= {"stdin": contract.stdin, "typed": contract.stdin}
            schema["not"] = {"required": ["stdin", "typed"]}
        return schema
    schema = _object({})
    if contract.kind == "http":
        _add(schema, "path", contract.path, required=True)
        _add(schema, "query", contract.query)
        _add(schema, "headers", contract.headers)
        if contract.body is not None:
            _put(schema, "body", contract.body)
    elif contract.kind == "graphql":
        _add(schema, "variables", contract.variables)
        _add(schema, "headers", contract.headers)
    elif contract.kind == "grpc":
        _put(schema, "request", contract.request if contract.request is not None else {})
        _add(schema, "metadata", contract.metadata)
    elif contract.kind == "event":
        _add(schema, "headers", contract.headers)
        _put(schema, "payload", contract.payload)
    elif contract.kind == "file":
        _add(schema, "parameters", contract.parameters, required=True)
        if contract.direction == "read":
            _put(schema, "content", contract.content)
    return schema


def _object(parameters: Parameters, required: bool = False) -> Schema:
    split = {name: split_parameter(schema) for name, schema in parameters.items()}
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {name: schema for name, (schema, _) in split.items()},
        "required": [name for name, (_, needed) in split.items() if needed or required],
    }


def _put(schema: Schema, name: str, value: Schema) -> None:
    schema["properties"][name] = value
    schema["required"].append(name)


def _add(schema: Schema, name: str, parameters: Parameters, required: bool = False) -> None:
    if not parameters:
        return
    group = _object(parameters, required)
    schema["properties"][name] = group
    if group["required"]:
        schema["required"].append(name)
