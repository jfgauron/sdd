"""How sdd uses real interfaces, and what it says when they break their contract."""

from __future__ import annotations

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
import yaml

from sdd import load_spec
from sdd.exchange import Options, Problem, answer, command_line, exchange, judge_delivery, prepare

BASE = {"feature": "demo", "title": "Demo", "summary": "s"}
ERRORS = {
    "ERR-001": {"title": "Gone", "code": "GONE", "when": "x"},
    "ERR-002": {"title": "Busy", "code": "BUSY", "when": "x"},
}


@pytest.fixture
def spec_of(tmp_path):
    def make(**contract):
        path = tmp_path / "demo.spec.yaml"
        data = {**BASE, "errors": ERRORS, "contracts": {"it": {"description": "d", **contract}}}
        path.write_text(yaml.safe_dump(data))
        return load_spec(path)

    return make


def program(tmp_path, code: str) -> str:
    """A command that runs some Python code."""
    path = tmp_path / "program.py"
    path.write_text(f"import json, os, sys, time\n{code}")
    return f"{sys.executable} {path}"


# --- cli --------------------------------------------------------------------------


def test_command_line_is_built_from_the_input(spec_of):
    spec = spec_of(
        kind="cli",
        command="tool 'sub command'",
        arguments={"files": {"type": "array"}, "to": {"type": "string"}},
        options={"-n": {"type": "integer"}, "--tag": {"type": "array"}, "--all": {}, "--no": {}},
        outcomes={0: {}},
    )
    given = {"to": "x y", "files": ["a", "b"], "-n": -1, "--tag": ["t", "-u"], "--all": True}

    assert command_line(spec.contracts["it"], {**given, "--no": False}) == [
        *("tool", "sub command", "-n", "-1", "--tag", "t", "--tag=-u", "--all", "a", "b", "x y")
    ]


def test_a_command_gets_its_directory_environment_and_input(spec_of, tmp_path, monkeypatch):
    monkeypatch.setenv("GONE", "1")
    code = "print(json.dumps([os.getcwd(), sys.stdin.read(), dict(os.environ)]))"
    spec = spec_of(
        kind="cli",
        command=program(tmp_path, code),
        stdin={"type": "string"},
        environment={"A": {"type": "string"}},
        outcomes={0: {"stdout": {"is_json": {"type": "array"}}, "stderr": "empty"}},
    )
    (tmp_path / "in").mkdir()
    options = Options(directory=str(tmp_path / "in"), environment={"B": "2", "GONE": None})

    seen = exchange(spec, "it", {"stdin": "hi", "environment": {"A": "1"}}, options)

    directory, stdin, environment = json.loads(seen.stdout)
    assert (directory, stdin) == (str(tmp_path / "in"), "hi")
    assert (environment["A"], environment["B"], "GONE" in environment) == ("1", "2", False)


@pytest.mark.parametrize(
    ("code", "outcome", "told"),
    [
        ("sys.exit(3)", {}, "gave the outcome 3, which the contract does not declare"),
        ("print('x')", {"stdout": "empty"}, "stdout is not empty"),
        ("print('x')", {"stdout": {"equals": "x"}}, "stdout is not 'x'"),
        ("print('x')", {"stdout": {"contains": ["x", "y"]}}, "stdout does not contain 'y'"),
        ("print('x')", {"stdout": {"pattern": "^y"}}, "stdout does not match '^y'"),
        ("print('x')", {"stdout": {"is_json": {}}}, "stdout is not JSON"),
        ("print('[]')", {"stdout": {"is_json": {"type": "object"}}}, "is not of type 'object'"),
        ("time.sleep(60)", {}, "did not end in 0.5 seconds"),
    ],
)
def test_a_command_that_breaks_its_contract(spec_of, tmp_path, code, outcome, told):
    spec = spec_of(kind="cli", command=program(tmp_path, code), outcomes={0: outcome})

    with pytest.raises(Problem) as caught:
        exchange(spec, "it", {}, Options(timeout=0.5 if "sleep" in code else 60))

    assert told in str(caught.value)


def test_a_command_that_does_not_exist(spec_of):
    with pytest.raises(Problem, match="cannot be run"):
        exchange(spec_of(kind="cli", command="no-such", outcomes={0: {}}), "it", {}, Options())


@pytest.mark.parametrize("typed", ["Ada\n", "Ada", ""])
def test_a_person_types_in_a_terminal(spec_of, tmp_path, typed):
    code = "print(sys.stdin.isatty(), sys.stdout.isatty(), repr(sys.stdin.read()))"
    spec = spec_of(
        kind="cli", command=program(tmp_path, code), stdin={"type": "string"}, outcomes={0: {}}
    )
    assert exchange(spec, "it", {"typed": typed}, Options()).stdout == f"True False {typed!r}\n"


def test_a_relative_program_is_in_the_project(spec_of, tmp_path, monkeypatch):
    (tmp_path / "build").mkdir()
    (tmp_path / "build" / "tool").write_text("#!/bin/sh\npwd\n")
    (tmp_path / "build" / "tool").chmod(0o755)
    (tmp_path / "in").mkdir()
    monkeypatch.chdir(tmp_path)
    spec = spec_of(kind="cli", command="build/tool", outcomes={0: {}})

    seen = exchange(spec, "it", {}, Options(directory=str(tmp_path / "in")))

    assert seen.stdout == f"{tmp_path / 'in'}\n"


def test_input_outside_the_contract_needs_an_outcome_that_says_so(spec_of, tmp_path):
    command = program(tmp_path, "sys.exit(2 if '--bad' in sys.argv else 0)")
    outcomes = {0: {}, 2: {"invalid_input": True}}
    spec = spec_of(kind="cli", command=command, outcomes=outcomes, options={"--ok": {}})

    assert exchange(spec, "it", {"--bad": True}, Options()).outcome == "2"
    with pytest.raises(Problem, match="does not have `invalid_input: true`"):
        exchange(spec, "it", {"--other": True}, Options())


# --- http -------------------------------------------------------------------------


@pytest.fixture
def server():
    """Answers with what the test puts in `server.reply`, and keeps the request."""

    class Handler(BaseHTTPRequestHandler):
        def handle_any(self):
            size = int(self.headers.get("Content-Length", 0))
            self.server.seen = (self.command, self.path, self.headers, self.rfile.read(size))
            status, headers, body = self.server.reply
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        do_GET = do_POST = do_PUT = handle_any

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    server.url = f"http://127.0.0.1:{server.server_port}/base/"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


def reply(status, value, **headers):
    return status, {"Content-Type": "application/json", **headers}, json.dumps(value).encode()


def test_a_request_is_built_from_the_input(spec_of, server):
    spec = spec_of(
        kind="http",
        endpoint="PUT /things/{id}",
        path={"id": {"type": "string"}},
        query={"tag": {"type": "array"}, "all": {"type": "boolean"}},
        headers={"X-Count": {"type": "integer"}},
        body={"type": "object"},
        outcomes={200: {"headers": {"X-Left": {"type": "integer", "required": True}}}},
    )
    server.reply = reply(200, {"a": 1}, **{"X-Left": "3"})
    given = {
        "path": {"id": "a/b c"},
        "query": {"tag": ["x", "y&z"], "all": True},
        "headers": {"X-Count": 2},
        "body": {"é": 1},
    }

    seen = exchange(spec, "it", given, Options(base_url=server.url))

    method, path, headers, body = server.seen
    assert (method, path) == ("PUT", "/base/things/a%2Fb%20c?tag=x&tag=y%26z&all=true")
    assert headers["X-Count"] == "2" and headers["Content-Type"] == "application/json"
    assert json.loads(body) == {"é": 1}
    assert (seen.status, seen.body, seen.headers["x-left"]) == (200, {"a": 1}, "3")


def test_a_form_is_sent_as_a_form(spec_of, server):
    server.reply = (200, {"Content-Type": "text/plain"}, b"ok")
    spec = spec_of(
        kind="http",
        endpoint="POST /login",
        body={"type": "object"},
        content_type="application/x-www-form-urlencoded",
        outcomes={200: {"body": {"const": "ok"}}},
    )

    exchange(spec, "it", {"body": {"user": "a b"}}, Options(base_url=server.url))

    assert server.seen[3] == b"user=a+b"


@pytest.mark.parametrize(
    ("answered", "told"),
    [
        ((500, {}, b"oops"), "gave the outcome 500"),
        (reply(200, {"a": 1}), "body: <root>: 'id' is a required property"),
        (reply(200, {"id": "x"}), "the header X-Left is missing"),
        (reply(409, {"code": "NEW"}), "the error code at /body/code is 'NEW'"),
        ((200, {"Content-Type": "application/json"}, b"{"), "the body says it is JSON"),
    ],
)
def test_an_answer_that_breaks_the_contract(spec_of, server, answered, told):
    server.reply = answered
    spec = spec_of(
        kind="http",
        endpoint="GET /things",
        error_code="/body/code",
        outcomes={
            200: {
                "headers": {"X-Left": {"type": "integer", "required": True}},
                "body": {"type": "object", "required": ["id"]},
            },
            409: {"errors": ["ERR-001", "ERR-002"]},
        },
    )

    with pytest.raises(Problem) as caught:
        exchange(spec, "it", {}, Options(base_url=server.url))

    assert told in str(caught.value)


def test_the_error_code_tells_errors_apart(spec_of, server):
    outcomes = {409: {"errors": ["ERR-001", "ERR-002"]}}
    server.reply = reply(409, {"code": "BUSY"})
    spec = spec_of(kind="http", endpoint="GET /", error_code="/body/code", outcomes=outcomes)
    assert exchange(spec, "it", {}, Options(base_url=server.url)).error == "ERR-002"


def test_a_server_that_is_not_there(spec_of, monkeypatch):
    spec = spec_of(kind="http", endpoint="GET /", outcomes={200: {}})
    with pytest.raises(Problem, match="no answer from http://127.0.0.1:1"):
        exchange(spec, "it", {}, Options(base_url="http://127.0.0.1:1"))
    monkeypatch.delenv("SDD_BASE_URL", raising=False)
    with pytest.raises(Problem, match="SDD_BASE_URL"):
        exchange(spec, "it", {}, Options())


def test_a_wrong_part_of_the_input_is_a_mistake_in_the_test(spec_of):
    spec = spec_of(kind="http", endpoint="GET /", outcomes={200: {}})
    with pytest.raises(Problem, match="has path, query, headers, body, not params"):
        exchange(spec, "it", {"params": {}}, Options())


# --- graphql ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("body", "outcome"),
    [
        ({"data": {"a": 1}}, "data"),
        ({"data": {"a": None}, "errors": [{"extensions": {"code": "GONE"}}]}, "partial"),
        ({"errors": [{"extensions": {"code": "GONE"}}]}, "error"),
    ],
)
def test_graphql_outcomes(spec_of, server, body, outcome):
    server.reply = reply(200, body)
    spec = spec_of(
        kind="graphql",
        document="{ a }",
        outcomes={"data": {}, "partial": {"errors": ["ERR-001"]}, "error": {"errors": ["ERR-001"]}},
    )

    seen = exchange(spec, "it", {}, Options(base_url=server.url))

    assert (seen.outcome, seen.error) == (outcome, None if outcome == "data" else "ERR-001")
    assert server.seen[1] == "/base/graphql"


def test_an_answer_that_is_not_graphql(spec_of, server):
    server.reply = (502, {}, b"bad gateway")
    spec = spec_of(kind="graphql", document="{ a }", outcomes={"data": {}})
    with pytest.raises(Problem, match="not a GraphQL answer"):
        exchange(spec, "it", {}, Options(base_url=server.url))


# --- event and file -----------------------------------------------------------------


def test_a_published_message_is_checked(spec_of):
    spec = spec_of(kind="event", channel="c", direction="published", payload={"required": ["id"]})
    assert exchange(spec, "it", {"payload": {"id": 1}}, Options()).outcome == "published"
    with pytest.raises(Problem, match="the message violates the contract"):
        exchange(spec, "it", {"payload": {}}, Options())


CONTENT = {"type": "array", "items": {"type": "object", "required": ["a"]}}


@pytest.mark.parametrize("form", ["json", "jsonl", "yaml", "csv"])
def test_files_are_written_and_read(spec_of, tmp_path, form):
    options = Options(directory=str(tmp_path / "root"))
    place = {"kind": "file", "path": "~/x/{n}." + form, "format": form, "content": CONTENT}
    place["parameters"] = {"n": {"type": "string"}}
    content = [{"a": "1", "b": "é"}]

    given = {"parameters": {"n": "f"}, "content": content}
    delivery = prepare(spec_of(**place, direction="read"), "it", given, options)
    assert delivery.refused == []
    assert delivery.given == {"path": str(tmp_path / "root" / "x" / f"f.{form}")}

    seen = exchange(
        spec_of(**place, direction="written"), "it", {"parameters": {"n": "f"}}, options
    )
    assert seen.content == content


@pytest.mark.parametrize(
    ("text", "told"),
    [(None, "was not written"), ("{", "is not json"), ("[{}]", "'a' is a required property")],
)
def test_a_written_file_that_breaks_the_contract(spec_of, tmp_path, text, told):
    if text is not None:
        (tmp_path / "f.json").write_text(text)
    spec = spec_of(kind="file", path="f.json", format="json", content=CONTENT, direction="written")
    with pytest.raises(Problem, match=told):
        exchange(spec, "it", {}, Options(directory=str(tmp_path)))


def test_the_feature_must_refuse_content_outside_the_contract(spec_of, tmp_path):
    spec = spec_of(
        kind="file",
        path="f.toml",
        format="toml",
        direction="read",
        content={"required": ["a"]},
        outcomes={"accepted": {}, "rejected": {"errors": ["ERR-001"], "invalid_input": True}},
    )
    refused = prepare(spec, "it", {"content": "b = 1"}, Options(directory=str(tmp_path))).refused
    assert refused

    assert judge_delivery(spec, "it", refused, "GONE").error == "ERR-001"
    with pytest.raises(Problem, match="the outcome is accepted"):
        judge_delivery(spec, "it", refused)
    with pytest.raises(Problem, match="does not declare in errors"):
        judge_delivery(spec, "it", refused, "BUSY")
    with pytest.raises(Problem, match="an error that has no code: ValueError"):
        judge_delivery(spec, "it", [], None, "ValueError: boom")
    with pytest.raises(Problem, match="not in the spec's error catalog"):
        judge_delivery(spec, "it", refused, "OTHER")


# --- for the other languages --------------------------------------------------------


def test_the_json_form(spec_of, tmp_path):
    spec = spec_of(
        kind="event",
        channel="c",
        direction="consumed",
        payload={"required": ["id"]},
        outcomes={"accepted": {}, "rejected": {"errors": ["ERR-001"]}},
    )
    specs = {"demo": (tmp_path / "demo.spec.yaml", spec)}
    ask = {"contract": "demo:it", "step": "prepare", "input": {"payload": {"id": 1}}}

    prepared = answer(specs, ask)
    assert prepared == {"ok": True, "given": {"payload": {"id": 1}}, "refused": []}
    judged = answer(specs, {"contract": "demo:it", "step": "judge", "refused": [], "error": "GONE"})
    assert (judged["ok"], judged["outcome"], judged["error"]) == (True, "rejected", "ERR-001")
    wrong = answer(specs, {"contract": "demo:it", "input": {}})
    assert wrong["ok"] is False and "in another way" in wrong["problem"]
