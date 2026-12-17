"""Use an interface the way its user does, and compare what comes back with its contract.

`exchange` runs the program, or sends the request, and judges the answer. For what a feature
reads (a consumed message, a file), `prepare` delivers the input and `judge_delivery` judges
what the feature made of it; the test's own code runs between the two.

Every language runtime uses this module, through `sdd exchange`: one implementation of each
protocol, and the same messages everywhere.
"""

from __future__ import annotations

import csv
import http.client
import io
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import tomllib
import urllib.parse
from collections.abc import Iterator, Mapping
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from jsonschema import Draft202012Validator

from .contracts import CLI_PARTS, TextRule, input_schema, mode, outcome_names, split_parameter
from .model import Spec
from .observer import Observer

SHOWN = 2000
"""How much of an output a failure message shows."""


class Problem(AssertionError):
    """The interface does not do what its contract says, or the test uses it wrongly."""


@dataclass(frozen=True)
class Options:
    """Where the interface is. Each kind uses its own part."""

    base_url: str | None = None
    """http, graphql, grpc: the server, e.g. http://127.0.0.1:8000 or 127.0.0.1:50051."""
    directory: str | None = None
    """The directory that the program runs in. file: what stands for the project, ~ or /."""
    environment: dict[str, str | None] = field(default_factory=dict)
    """cli: variables added to the test's own, or removed (None)."""
    timeout: float = 60
    """Seconds before a command or a request is given up."""
    base_dir: str = "."
    """grpc: the directory of the spec file, where `proto` starts from."""
    environ: Mapping[str, str] | None = None
    """cli: the variables of the test itself; those of this process when None."""
    observer: Observer | None = None
    """cli: sees what the command does."""


@dataclass(frozen=True)
class Exchange:
    """What one use of an interface gave."""

    contract: str
    outcome: str
    """The exit code, the status, or the name of the outcome."""
    error: str | None
    """The catalog error, when the contract tells which one it is."""
    observation: dict[str, Any]
    """What came back: stdout, body, response... Also readable as attributes."""

    def __getattr__(self, name: str) -> Any:
        try:
            return self.__dict__["observation"][name]
        except KeyError:
            raise AttributeError(name) from None


def schema_problems(schema: dict[str, Any], value: Any) -> list[str]:
    validator = Draft202012Validator(schema, format_checker=Draft202012Validator.FORMAT_CHECKER)
    errors = sorted(validator.iter_errors(value), key=lambda e: [str(p) for p in e.path])
    return [f"{'/'.join(map(str, e.path)) or '<root>'}: {e.message}" for e in errors]


def exchange(spec: Spec, name: str, given: Mapping[str, Any], options: Options) -> Exchange:
    """Use the interface once with `given`, and check the answer against the contract."""
    contract = _contract(spec, name, "exchange")
    given = dict(given)
    _check_groups(name, contract, given)
    refused = schema_problems(input_schema(contract), given)
    if contract.kind in ("event", "file") and refused:
        what = "message" if contract.kind == "event" else "input"
        raise Problem(_report(f"`{name}`: the {what} violates the contract", refused))
    outcome, observation = _DRIVERS[contract.kind](contract, given, options)
    return _judge(spec, name, contract, outcome, observation, refused)


@dataclass(frozen=True)
class Delivery:
    """An input on its way to the feature."""

    given: dict[str, Any]
    """What the feature gets: `path` for a file, `payload` and `headers` for a message."""
    refused: list[str]
    """Why the contract does not allow the input; empty when it does."""


def prepare(spec: Spec, name: str, given: Mapping[str, Any], options: Options) -> Delivery:
    """Put the input where the feature reads it: write the file, or check the message."""
    contract = _contract(spec, name, "deliver")
    given = dict(given)
    _check_groups(name, contract, given)
    if contract.kind == "event":
        return Delivery(given, schema_problems(input_schema(contract), given))
    if "content" not in given:
        raise Problem(f"`{name}`: give the content of the file")
    content = given["content"]
    text = content if isinstance(content, str) else _format(name, contract.format, content)
    path = _path(name, contract, given, options)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    try:
        parsed = _parse(contract.format, text)
    except ValueError as exc:
        refused = [f"content: not {contract.format}: {exc}"]
    else:
        refused = schema_problems(input_schema(contract), {**given, "content": parsed})
    return Delivery({"path": str(path)}, refused)


def judge_delivery(
    spec: Spec, name: str, refused: list[str], code: Any = None, message: str = ""
) -> Exchange:
    """What the feature did with a delivered input: `code` is the error it gave, or None.

    An error without a code has only a `message`: that is a crash, not a refusal.
    """
    contract = _contract(spec, name, "deliver")
    if code is None and message:
        raise Problem(f"`{name}` failed with an error that has no code: {message}")
    if code is None:
        return _judge(spec, name, contract, "accepted", {}, refused)
    error_id = find_error(spec, code)
    if error_id is None:
        raise Problem(
            f"`{name}` failed with {message or code} (code {code!r}), which is not in the "
            "spec's error catalog"
        )
    observation = {"code": spec.errors[error_id].code}
    return _judge(spec, name, contract, "rejected", observation, refused, error_id)


def find_error(spec: Spec, code: Any) -> str | None:
    """The ID of the catalog error with this code or ID."""
    return next((i for i, e in spec.errors.items() if code in (i, e.code)), None)


# --- judging --------------------------------------------------------------------


def _contract(spec: Spec, name: str, wanted: str) -> Any:
    contract = spec.contracts[name]
    if mode(contract) != wanted:
        raise Problem(f"`{name}` is a {contract.kind} contract that a test uses in another way")
    return contract


def _report(title: str, problems: list[str]) -> str:
    return f"{title}:\n  - " + "\n  - ".join(problems)


def _check_groups(name: str, contract: Any, given: dict[str, Any]) -> None:
    """The parts of an input are sdd's own words: a wrong one is a mistake in the test."""
    if contract.kind == "cli":
        return
    known = {
        "http": ["path", "query", "headers", "body"],
        "graphql": ["variables", "headers"],
        "grpc": ["request", "metadata"],
        "event": ["payload", "headers"],
        "file": ["parameters", "content"] if mode(contract) == "deliver" else ["parameters"],
    }[contract.kind]
    unknown = sorted(set(given) - set(known))
    if unknown:
        raise Problem(
            f"`{name}`: the input of a {contract.kind} contract has {', '.join(known)}, "
            f"not {', '.join(unknown)}"
        )


def _judge(
    spec: Spec,
    name: str,
    contract: Any,
    outcome: str,
    observation: dict[str, Any],
    refused: list[str],
    error: str | None = None,
) -> Exchange:
    shown = _shown(observation)
    declared = contract.results.get(outcome)
    if declared is None:
        raise Problem(
            f"`{name}` gave the outcome {outcome}, which the contract does not declare "
            f"(it has {', '.join(outcome_names(contract))}){shown}"
        )
    if refused and not declared.invalid_input:
        raise Problem(
            _report(f"`{name}`: the input violates the contract", refused)
            + f"\nbut the outcome is {outcome}, which does not have `invalid_input: true`{shown}"
        )
    problems = _CHECKS.get(contract.kind, lambda *_: [])(declared, observation)
    if error is not None:
        if error not in declared.errors:
            problems.append(f"gave {error}, which this outcome does not declare in errors")
    else:
        error = _find_declared(spec, contract, declared, observation, problems)
    if problems:
        raise Problem(_report(f"`{name}`, outcome {outcome}", problems) + shown)
    return Exchange(name, outcome, error, observation)


def _find_declared(
    spec: Spec, contract: Any, declared: Any, observation: dict[str, Any], problems: list[str]
) -> str | None:
    if not declared.errors:
        return None
    pointer = getattr(contract, "error_code", None)
    if pointer is None:
        return declared.errors[0] if len(declared.errors) == 1 else None
    code = _lookup(observation, pointer)
    for error_id in declared.errors:
        if code in (error_id, spec.errors[error_id].code):
            return error_id
    expected = ", ".join(f"{e} ({spec.errors[e].code})" for e in declared.errors)
    problems.append(f"the error code at {pointer} is {code!r}, expected one of {expected}")
    return None


def _lookup(value: Any, pointer: str) -> Any:
    for part in pointer.split("/")[1:]:
        part = part.replace("~1", "/").replace("~0", "~")
        if isinstance(value, list) and part.isdigit() and int(part) < len(value):
            value = value[int(part)]
        elif isinstance(value, dict) and part in value:
            value = value[part]
        else:
            return None
    return value


def _shown(observation: dict[str, Any]) -> str:
    lines = []
    for key, value in observation.items():
        if value in (None, "", {}, []):
            continue
        text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        if len(text) > SHOWN:
            text = f"{text[:SHOWN]}... ({len(text)} characters)"
        lines.append(f"\n{key}: {text}")
    return "".join(lines)


def _text_problems(label: str, rule: Any, text: str) -> list[str]:
    if rule == "any":
        return []
    if rule == "empty":
        return [] if text == "" else [f"{label} is not empty"]
    assert isinstance(rule, TextRule)
    problems = []
    if rule.equals is not None and text != rule.equals:
        problems.append(f"{label} is not {rule.equals!r}")
    for part in rule.contains or []:
        if part not in text:
            problems.append(f"{label} does not contain {part!r}")
    if rule.pattern is not None and not re.search(rule.pattern, text, re.MULTILINE):
        problems.append(f"{label} does not match {rule.pattern!r}")
    if rule.is_json is not None:
        try:
            value = json.loads(text)
        except ValueError as exc:
            problems.append(f"{label} is not JSON: {exc}")
        else:
            problems += [f"{label}: {p}" for p in schema_problems(rule.is_json, value)]
    return problems


def _cli_problems(declared: Any, seen: dict[str, Any]) -> list[str]:
    return _text_problems("stdout", declared.stdout, seen["stdout"]) + _text_problems(
        "stderr", declared.stderr, seen["stderr"]
    )


def _http_problems(declared: Any, seen: dict[str, Any]) -> list[str]:
    problems = []
    for name, schema in declared.headers.items():
        rest, required = split_parameter(schema)
        value = seen["headers"].get(name.lower())
        if value is None:
            if required:
                problems.append(f"the header {name} is missing")
            continue
        problems += [f"header {name}: {p}" for p in schema_problems(rest, _typed(rest, value))]
    if declared.body is not None:
        problems += [f"body: {p}" for p in schema_problems(declared.body, seen["body"])]
    return problems


def _typed(schema: dict[str, Any], text: str) -> Any:
    """A header is text: read it as the number or boolean its schema asks for."""
    if schema.get("type") in ("integer", "number", "boolean"):
        try:
            return json.loads(text)
        except ValueError:
            return text
    return text


def _graphql_problems(declared: Any, seen: dict[str, Any]) -> list[str]:
    if declared.data is None:
        return []
    return [f"data: {p}" for p in schema_problems(declared.data, seen["data"])]


def _grpc_problems(declared: Any, seen: dict[str, Any]) -> list[str]:
    if declared.response is None:
        return []
    response = seen["response"]
    messages = response if isinstance(response, list) else [response]
    return [f"response: {p}" for m in messages for p in schema_problems(declared.response, m)]


_CHECKS = {
    "cli": _cli_problems,
    "http": _http_problems,
    "graphql": _graphql_problems,
    "grpc": _grpc_problems,
}


# --- cli ------------------------------------------------------------------------


def command_line(contract: Any, given: Mapping[str, Any]) -> list[str]:
    """The words of the command. Words the contract does not have are passed on as well."""
    words = shlex.split(contract.command)
    if "/" in words[0]:
        words[0] = os.path.abspath(words[0])  # it starts from the project, not `directory`
    names = [n for n in given if n not in CLI_PARTS]
    for name in (n for n in names if n.startswith("-")):
        value = given[name]
        for one in value if isinstance(value, list) else [value]:
            if one is True:
                words.append(name)
            elif one is not False and one is not None:
                text = _word(one)
                joined = text.startswith("-") and name.startswith("--")
                words += [f"{name}={text}"] if joined else [name, text]
    positional = [n for n in contract.arguments if n in given]
    positional += [n for n in names if not n.startswith("-") and n not in contract.arguments]
    for name in positional:
        value = given[name]
        words += [_word(one) for one in (value if isinstance(value, list) else [value])]
    return words


def _word(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def _run_command(contract: Any, given: dict[str, Any], options: Options) -> tuple[str, dict]:
    words = command_line(contract, given)
    environment = command_environment(given, options)
    stdin, typed = given.get("stdin"), given.get("typed")
    with _terminal(str(typed)) if typed is not None else nullcontext() as terminal:
        source = subprocess.DEVNULL if stdin is None else subprocess.PIPE
        try:
            if options.observer is not None:
                if shutil.which(words[0], path=environment.get("PATH", os.defpath)) is None:
                    raise FileNotFoundError(f"no program {words[0]}")
                words = options.observer.command(words)
            process = subprocess.Popen(
                words,
                cwd=options.directory,
                env=environment,
                stdin=source if terminal is None else terminal,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                start_new_session=True,
            )
        except OSError as exc:
            raise Problem(f"`{contract.command}` cannot be run: {exc}") from None
        out, err = _communicate(process, contract, stdin, options)
    code = process.returncode
    if code < 0:
        code = 128 - code  # as a shell tells it
    seen = {"exit_code": code, "stdout": _decode(out), "stderr": _decode(err)}
    return str(code), seen


def command_environment(given: Mapping[str, Any], options: Options) -> dict[str, str]:
    environment = dict(os.environ if options.environ is None else options.environ)
    for name, value in {**options.environment, **given.get("environment", {})}.items():
        environment.pop(name, None)
        if value is not None:
            environment[name] = _word(value)
    return environment


@contextmanager
def _terminal(typed: str) -> Iterator[int]:
    """A terminal in which a person typed some text, then Ctrl-D: the end of the input."""
    import pty
    import termios

    keyboard, terminal = pty.openpty()
    try:
        mode = termios.tcgetattr(terminal)
        mode[3] &= ~termios.ECHO
        termios.tcsetattr(terminal, termios.TCSANOW, mode)
        end = "\x04" if not typed or typed.endswith("\n") else "\x04\x04"
        os.write(keyboard, (typed + end).encode())
        yield terminal
    finally:
        os.close(keyboard)
        os.close(terminal)


def _communicate(
    process: subprocess.Popen[bytes], contract: Any, stdin: Any, options: Options
) -> tuple[bytes, bytes]:
    try:
        return process.communicate(
            None if stdin is None else str(stdin).encode(), timeout=options.timeout
        )
    except subprocess.TimeoutExpired:
        told = f"`{contract.command}` did not end in {options.timeout:g} seconds"
        if options.observer is not None and (left := options.observer.left_behind()):
            told = f"`{contract.command}` ended, but left this running: {left}"
        _kill(process)
        out, err = process.communicate()
        raise Problem(told + _shown({"stdout": _decode(out), "stderr": _decode(err)})) from None
    except BaseException:
        _kill(process)
        raise


def _kill(process: subprocess.Popen[bytes]) -> None:
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        process.kill()


def _decode(data: bytes) -> str:
    return data.decode("utf-8", "replace")


# --- http and graphql -----------------------------------------------------------


def _send_request(contract: Any, given: dict[str, Any], options: Options) -> tuple[str, dict]:
    path = contract.route
    for name in contract.path:
        if name not in given.get("path", {}):
            raise Problem(f"give a value for {{{name}}} in the path")
        value = urllib.parse.quote(_word(given["path"][name]), safe="")
        path = path.replace(f"{{{name}}}", value)
    query = _query(given.get("query", {}))
    if query:
        path += f"?{query}"
    headers = {name: _word(value) for name, value in given.get("headers", {}).items()}
    data = None
    if "body" in given:
        data = _body(contract.content_type, given["body"])
        headers = {"Content-Type": contract.content_type, **headers}
    status, seen, raw = _request(contract.method, path, headers, data, options)
    if not raw:
        body: Any = None
    elif _is_json(seen.get("content-type", "")):
        try:
            body = json.loads(raw)
        except ValueError as exc:
            raise Problem(f"the body says it is JSON, but {exc}:\n{_decode(raw)[:SHOWN]}") from None
    else:
        body = _decode(raw)
    return str(status), {"status": status, "headers": seen, "body": body}


def _query(values: Mapping[str, Any]) -> str:
    pairs = [
        (name, _word(one))
        for name, value in values.items()
        for one in (value if isinstance(value, list) else [value])
        if one is not None
    ]
    return urllib.parse.urlencode(pairs)


def _is_json(content_type: str) -> bool:
    kind = content_type.split(";")[0].strip().lower()
    return kind == "application/json" or kind.endswith("+json")


def _body(content_type: str, value: Any) -> bytes:
    if _is_json(content_type):
        return json.dumps(value, ensure_ascii=False).encode()
    if content_type.startswith("application/x-www-form-urlencoded") and isinstance(value, dict):
        return _query(value).encode()
    return _word(value).encode()


def _request(
    method: str, path: str, headers: dict[str, str], data: bytes | None, options: Options
) -> tuple[int, dict[str, str], bytes]:
    url = urllib.parse.urlsplit(_base_url(options))
    if url.scheme not in ("http", "https") or not url.hostname:
        raise Problem(f"the base URL must look like http://host:port, not {url.geturl()!r}")
    kind = http.client.HTTPSConnection if url.scheme == "https" else http.client.HTTPConnection
    connection = kind(url.hostname, url.port, timeout=options.timeout)
    try:
        connection.request(method, url.path.rstrip("/") + path, body=data, headers=headers)
        response = connection.getresponse()
        raw = response.read()
    except (OSError, http.client.HTTPException) as exc:
        raise Problem(
            f"{method} {path}: no answer from {url.geturl()}: {exc or type(exc).__name__}"
        ) from None
    finally:
        connection.close()
    seen: dict[str, str] = {}
    for name, value in response.getheaders():
        key = name.lower()
        seen[key] = f"{seen[key]}, {value}" if key in seen else value
    return response.status, seen, raw


def _base_url(options: Options) -> str:
    url = options.base_url or os.environ.get("SDD_BASE_URL")
    if not url:
        raise Problem("the test must say where the server is: give a base URL, or SDD_BASE_URL")
    return url


def _query_graphql(contract: Any, given: dict[str, Any], options: Options) -> tuple[str, dict]:
    sent = {"query": contract.document, "variables": given.get("variables", {})}
    headers = {name: _word(value) for name, value in given.get("headers", {}).items()}
    headers = {"Content-Type": "application/json", "Accept": "application/json", **headers}
    data = json.dumps(sent, ensure_ascii=False).encode()
    status, _, raw = _request("POST", contract.endpoint, headers, data, options)
    try:
        answer = json.loads(raw)
    except ValueError:
        answer = None
    if not isinstance(answer, dict) or not ("data" in answer or "errors" in answer):
        raise Problem(f"not a GraphQL answer (status {status}):\n{_decode(raw)[:SHOWN]}")
    value, errors = answer.get("data"), answer.get("errors") or []
    outcome = "data" if not errors else "error" if value is None else "partial"
    return outcome, {"data": value, "errors": errors}


# --- grpc -----------------------------------------------------------------------


def _call_grpc(contract: Any, given: dict[str, Any], options: Options) -> tuple[str, dict]:
    try:
        import grpc
        from google.protobuf import json_format
    except ImportError:
        raise Problem(GRPC_MISSING) from None
    method, classes = load_method(contract, Path(options.base_dir))
    request_class = classes[method.input_type.full_name]
    response_class = classes[method.output_type.full_name]

    def message(value: Any) -> Any:
        try:
            return json_format.ParseDict(value, request_class())
        except json_format.ParseError as exc:
            raise Problem(f"the request is not a {method.input_type.full_name}: {exc}") from None

    def plain(value: Any) -> Any:
        return json_format.MessageToDict(value, preserving_proto_field_name=True)

    asked = given.get("request", [] if method.client_streaming else {})
    if method.client_streaming != isinstance(asked, list):
        kind = "a list of messages" if method.client_streaming else "one message"
        raise Problem(f"the request of {contract.method} is {kind}")
    request = iter([message(one) for one in asked]) if method.client_streaming else message(asked)
    metadata = [(name.lower(), _word(v)) for name, v in given.get("metadata", {}).items()]
    target, secure = _grpc_target(_base_url(options))
    if secure:
        channel = grpc.secure_channel(target, grpc.ssl_channel_credentials())
    else:
        channel = grpc.insecure_channel(target)
    shape = ("stream" if method.client_streaming else "unary") + (
        "_stream" if method.server_streaming else "_unary"
    )
    with channel:
        call = getattr(channel, shape)(
            f"/{contract.method}",
            request_serializer=request_class.SerializeToString,
            response_deserializer=response_class.FromString,
        )
        response: Any = [] if method.server_streaming else None
        try:
            if method.server_streaming:
                running = call(request, metadata=metadata, timeout=options.timeout)
                for one in running:
                    response.append(plain(one))
            else:
                answer, running = call.with_call(
                    request, metadata=metadata, timeout=options.timeout
                )
                response = plain(answer)
        except grpc.RpcError as exc:
            running = exc  # it is the finished call as well
        found = [*(running.initial_metadata() or ()), *(running.trailing_metadata() or ())]
        status = running.code().name
        details = running.details() or ""
    seen = {k: v if isinstance(v, str) else v.hex() for k, v in found}
    return status, {"status": status, "message": details, "response": response, "metadata": seen}


GRPC_MISSING = (
    "gRPC contracts need the packages grpcio and grpcio-tools: install sdd with its extra, "
    "e.g. pip install './vendor/sdd[grpc]'"
)


def _grpc_target(url: str) -> tuple[str, bool]:
    scheme, separator, rest = url.partition("://")
    if not separator:
        return url, False
    return rest.rstrip("/"), scheme in ("https", "grpcs")


def load_method(contract: Any, base_dir: Path) -> tuple[Any, dict[str, Any]]:
    """The contract's method in its .proto file, and the message classes of the file."""
    from importlib import resources

    from google.protobuf import descriptor_pb2, descriptor_pool, message_factory

    proto = (base_dir / contract.proto).resolve()
    root = (base_dir / contract.proto_root).resolve() if contract.proto_root else proto.parent
    if not proto.is_file() or not proto.is_relative_to(root):
        raise Problem(f"the .proto file {proto} is not a file in {root}")
    included = str(resources.files("grpc_tools") / "_proto")
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "set"
        arguments = [f"-I{root}", f"-I{included}", "--include_imports"]
        # In a process of its own: protoc writes its errors to the real stderr.
        done = subprocess.run(
            [
                *(sys.executable, "-m", "grpc_tools.protoc", *arguments),
                *(f"--descriptor_set_out={out}", str(proto)),
            ],
            capture_output=True,
            text=True,
        )
        if done.returncode != 0:
            raise Problem(f"{proto.name} cannot be compiled:\n{done.stderr.strip()}")
        files = descriptor_pb2.FileDescriptorSet.FromString(out.read_bytes())
    pool = descriptor_pool.DescriptorPool()
    for file in files.file:
        pool.Add(file)  # imports come first
    service_name, _, method_name = contract.method.partition("/")
    try:
        method = pool.FindServiceByName(service_name).FindMethodByName(method_name)
    except KeyError:
        method = None
    if method is None:
        raise Problem(f"{proto.name} has no method {contract.method}")
    classes = {
        m.full_name: message_factory.GetMessageClass(m)
        for m in (method.input_type, method.output_type)
    }
    return method, classes


# --- event and file -------------------------------------------------------------


def _see_message(contract: Any, given: dict[str, Any], options: Options) -> tuple[str, dict]:
    return "published", given


def _read_file(contract: Any, given: dict[str, Any], options: Options) -> tuple[str, dict]:
    path = _path(contract.path, contract, given, options)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise Problem(f"`{contract.path}` was not written: {exc.strerror}") from None
    except UnicodeDecodeError as exc:
        raise Problem(f"`{contract.path}` is not UTF-8 text: {exc}") from None
    try:
        content = _parse(contract.format, text)
    except ValueError as exc:
        raise Problem(f"`{contract.path}` is not {contract.format}: {exc}") from None
    problems = [f"content: {p}" for p in schema_problems(contract.content, content)]
    if problems:
        raise Problem(_report(f"`{contract.path}`", problems) + _shown({"content": text}))
    return "written", {"path": str(path), "content": content}


def _path(name: str, contract: Any, given: dict[str, Any], options: Options) -> Path:
    path = contract.path
    for parameter in contract.parameters:
        if parameter not in given.get("parameters", {}):
            raise Problem(f"`{name}`: give a value for {{{parameter}}} in the path")
        value = _word(given["parameters"][parameter])
        if ".." in value.split("/"):
            raise Problem(f"`{name}`: {parameter} cannot contain '..'")
        path = path.replace(f"{{{parameter}}}", value)
    return Path(options.directory or ".").resolve() / path.removeprefix("~/").lstrip("/")


def _parse(kind: str, text: str) -> Any:
    if kind == "text":
        return text
    if kind == "json":
        return json.loads(text)
    if kind == "jsonl":
        return [json.loads(line) for line in text.splitlines() if line.strip()]
    if kind == "toml":
        return _plain(tomllib.loads(text))
    if kind == "csv":
        return _read_csv(text)
    try:
        return _plain(yaml.safe_load(text))
    except yaml.YAMLError as exc:
        raise ValueError(str(exc)) from exc


def _plain(value: Any) -> Any:
    """JSON-like data: dates become ISO text."""
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_plain(v) for v in value]
    return value.isoformat() if hasattr(value, "isoformat") else value


def _read_csv(text: str) -> list[dict[str, str]]:
    rows = list(csv.reader(io.StringIO(text), strict=True))
    if not rows:
        return []
    header, *lines = rows
    for number, line in enumerate(lines, start=2):
        if line and len(line) != len(header):
            raise ValueError(f"line {number} has {len(line)} values, the header has {len(header)}")
    return [dict(zip(header, line, strict=True)) for line in lines if line]


def _format(name: str, kind: str, content: Any) -> str:
    if kind == "json":
        return json.dumps(content, ensure_ascii=False, indent=2) + "\n"
    if kind == "jsonl" and isinstance(content, list):
        return "".join(json.dumps(one, ensure_ascii=False) + "\n" for one in content)
    if kind == "yaml":
        return yaml.safe_dump(content, sort_keys=False, allow_unicode=True)
    if kind == "csv" and isinstance(content, list) and all(isinstance(r, dict) for r in content):
        columns = list(dict.fromkeys(key for row in content for key in row))
        out = io.StringIO()
        writer = csv.DictWriter(out, columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows(content)
        return out.getvalue()
    raise Problem(f"`{name}`: give this {kind} content as text")


_DRIVERS = {
    "cli": _run_command,
    "http": _send_request,
    "graphql": _query_graphql,
    "grpc": _call_grpc,
    "event": _see_message,
    "file": _read_file,
}


# --- `sdd exchange`: the same, for the other languages --------------------------


def options_of(asked: Mapping[str, Any], path: Path) -> Options:
    given = {k: v for k, v in (asked.get("options") or {}).items() if v is not None}
    return Options(**given, environ=asked.get("environ"), base_dir=str(path.parent))


def answer(specs: Mapping[str, tuple[Path, Spec]], asked: Mapping[str, Any]) -> dict[str, Any]:
    """One request of a language runtime, without a session: nobody sees side effects.

    See docs/development.md for its form.
    """
    feature, _, name = str(asked["contract"]).partition(":")
    path, spec = specs[feature]
    options = options_of(asked, path)
    step = asked.get("step", "exchange")
    try:
        if step == "prepare":
            return told_delivery(prepare(spec, name, asked.get("input") or {}, options))
        if step == "judge":
            return told(judge_answer(spec, name, asked))
        return told(exchange(spec, name, asked.get("input") or {}, options))
    except Problem as exc:
        return {"ok": False, "problem": str(exc)}


def judge_answer(spec: Spec, name: str, asked: Mapping[str, Any]) -> Exchange:
    return judge_delivery(
        spec, name, asked.get("refused") or [], asked.get("error"), asked.get("message") or ""
    )


def told_delivery(delivery: Delivery) -> dict[str, Any]:
    return {"ok": True, "given": delivery.given, "refused": delivery.refused}


def told(result: Exchange) -> dict[str, Any]:
    return {
        "ok": True,
        "outcome": result.outcome,
        "error": result.error,
        "observation": result.observation,
    }
