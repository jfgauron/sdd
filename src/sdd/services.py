"""What stands behind the services of wiring.yaml, and what it sees.

`before()` starts a look and `after()` gives what happened since: calls, rows, events, cache
keys. The program cannot tell sdd anything here; the service sees it.

Tests do not share services: each running test has a `Set` of its own, with its own addresses.
The next test uses it again.
"""

from __future__ import annotations

import glob
import http.client
import json
import os
import re
import shlex
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
from collections import Counter
from collections.abc import Callable, Mapping
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .effects import Effects, TableChange
from .wiring import Service, Wiring, WiringError

LOCAL = "127.0.0.1"
START_SECONDS = 60


def free_port() -> int:
    with socket.socket() as found:
        found.bind((LOCAL, 0))
        return found.getsockname()[1]


class Backend:
    """One service. Its subclasses know its protocol."""

    port: int = 0
    direct: str = ""
    """The address for the tests themselves: what they do there is not a side effect."""
    given = False
    """A test has the direct address, so it can have changed the content."""

    def __init__(self, name: str, service: Service, wiring: Wiring) -> None:
        self.name, self.service, self.wiring = name, service, wiring

    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass

    @property
    def address(self) -> str:
        return f"http://{LOCAL}:{self.port}"

    def variables(self) -> dict[str, str]:
        return self.service.variables(self.address, LOCAL, self.port)

    def owns(self, address: str) -> bool:
        """If this address (tcp 127.0.0.1:80) is the service: it sees what arrives there."""
        return bool(self.port) and address.split(" ", 1)[1] in (
            f"{LOCAL}:{self.port}",
            f"[::1]:{self.port}",
        )

    def new_test(self) -> None:
        """Forget the answers and the content of the test before."""

    def before(self, directory: str | None) -> Any:
        return None

    def after(self, state: Any, directory: str | None) -> Effects:
        return Effects()

    def set_answers(self, operation: str, answers: list[Mapping[str, Any]]) -> None:
        raise WiringError(f"`{self.name}` gives no answers that a test can choose")

    def received(self) -> list[dict[str, Any]]:
        """What arrived in this test: calls (`operation`, `body`...) or events (`event`, `body`)."""
        raise WiringError(f"`{self.name}` does not keep what it receives")


class Fake(Backend):
    """A fake records each operation, and the requests that are no operation."""

    def __init__(self, name: str, service: Service, wiring: Wiring) -> None:
        super().__init__(name, service, wiring)
        self.seen: list[dict[str, Any]] = []  # operation, request, body...
        self.answers: dict[str, list[dict[str, Any]]] = {}
        self.first = 0
        self.lock = threading.Lock()

    def new_test(self) -> None:
        with self.lock:
            self.answers.clear()
            self.first = len(self.seen)

    def received(self) -> list[dict[str, Any]]:
        with self.lock:
            return list(self.seen[self.first :])

    def set_answers(self, operation: str, answers: list[Mapping[str, Any]]) -> None:
        """One for each request, in order; the last one also for those that follow."""
        if operation not in self.service.operations:
            known = ", ".join(self.service.operations) or "none"
            raise WiringError(f"`{self.name}` has no operation `{operation}` (it has {known})")
        with self.lock:
            self.answers[operation] = [dict(answer) for answer in answers]

    def record(self, operation: str | None, request: str, body: Any = None) -> dict[str, Any]:
        with self.lock:
            self.seen.append({"operation": operation, "request": request, "body": body})
            chosen = self.answers.get(operation or "")
            if chosen:
                return chosen.pop(0) if len(chosen) > 1 else chosen[0]
        return self.service.operations[operation].answer if operation else {}

    def before(self, directory: str | None) -> int:
        with self.lock:
            return len(self.seen)

    def after(self, state: int, directory: str | None) -> Effects:
        with self.lock:
            new = self.seen[state:]
        return Effects(
            calls=[(self.name, one["operation"]) for one in new if one["operation"]],
            unexplained=[
                f"`{self.name}` got {one['request']}, which is no operation of it in wiring.yaml"
                for one in new
                if one["operation"] is None
            ],
        )


HOP_HEADERS = ("content-length", "transfer-encoding", "connection", "server", "date")


class FakeHttp(Fake):
    """With `start`, a program of the project gives the answers that a test does not choose."""

    behind: Other | None = None

    def new_test(self) -> None:
        super().new_test()
        self._forget()

    def _forget(self) -> None:
        if self.behind is not None:
            self.behind.halt()
            self.behind = None

    def _program(self) -> Other:
        """Started when a test needs it, and again for the next test: it can keep a state."""
        with self.starting:
            if self.behind is None:
                behind = Other(self.name, self.service, self.wiring)
                behind.launch_alone()
                self.behind = behind
            return self.behind

    @property
    def direct(self) -> str:  # type: ignore[override]
        return f"http://{self._program().direct}" if self.service.start else self.address

    def _ask(self, handler: BaseHTTPRequestHandler, sent: bytes) -> dict[str, Any]:
        there = http.client.HTTPConnection(self._program().direct, timeout=START_SECONDS)
        headers = {
            name: value
            for name, value in handler.headers.items()
            if name.lower() not in ("host", "connection", "transfer-encoding", "content-length")
        }
        try:
            there.request(handler.command, handler.path, sent or None, headers)
            told = there.getresponse()
            data = told.read()
        except (OSError, http.client.HTTPException) as exc:
            return {"status": 502, "body": f"{self.name}: its program gave no answer: {exc}"}
        finally:
            there.close()
        found = {k: v for k, v in told.getheaders() if k.lower() not in HOP_HEADERS}
        length = told.getheader("Content-Length")
        return {"status": told.status, "headers": found, "data": data, "length": length}

    def start(self) -> None:
        self.starting = threading.Lock()
        fake = self
        routes = [
            (name, *_route(operation.request))
            for name, operation in self.service.operations.items()
        ]

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args: Any) -> None:
                pass

            def handle_one_request(self) -> None:
                self.raw_requestline = self.rfile.readline(65537)
                if not self.raw_requestline:
                    self.close_connection = True
                elif self.parse_request():
                    self.reply()
                    self.wfile.flush()

            def reply(self) -> None:
                sent = self._read()
                path = urllib.parse.urlsplit(self.path).path
                found = next(
                    (
                        name
                        for name, method, pattern in routes
                        if method == self.command and pattern.fullmatch(path)
                    ),
                    None,
                )
                answer = fake.record(found, f"{self.command} {path}", _readable(sent))
                if answer.get("disconnect"):
                    self.close_connection = True
                    return
                if fake.service.start and found and not answer:
                    answer = fake._ask(self, sent)
                body = answer.get("body")
                data = body.encode() if isinstance(body, str) else json.dumps(body).encode()
                data = answer.get("data", b"" if body is None else data)
                headers = {str(k): str(v) for k, v in (answer.get("headers") or {}).items()}
                if data and "content-type" not in {name.lower() for name in headers}:
                    headers["Content-Type"] = "application/json"
                self.send_response(int(answer.get("status", 200 if found else 501)))
                headers["Content-Length"] = str(answer.get("length") or len(data))
                for name, value in headers.items():
                    self.send_header(name, value)
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(data)

            def _read(self) -> bytes:
                if "chunked" in self.headers.get("Transfer-Encoding", "").lower():
                    data = b""
                    while size := int(self.rfile.readline().split(b";")[0], 16):
                        data += self.rfile.read(size + 2)[:size]
                    while self.rfile.readline().strip():
                        pass
                    return data
                return self.rfile.read(int(self.headers.get("Content-Length", 0)))

        self.server = ThreadingHTTPServer((LOCAL, 0), Handler)
        self.server.daemon_threads = True
        self.port = self.server.server_port
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def stop(self) -> None:
        self._forget()
        self.server.shutdown()
        self.server.server_close()


def _readable(data: bytes) -> Any:
    """JSON as what it says, other text as text, and nothing as None."""
    if not data:
        return None
    text = data.decode("utf-8", "replace")
    try:
        return json.loads(text)
    except ValueError:
        return text


def _route(request: str) -> tuple[str, re.Pattern[str]]:
    method, path = request.split(" ", 1)
    parts = re.split(r"\{[^{}]+\}", path)
    return method, re.compile("[^/]+".join(re.escape(part) for part in parts))


class FakeGrpc(Fake):
    @property
    def address(self) -> str:
        return f"{LOCAL}:{self.port}"

    def start(self) -> None:
        from concurrent import futures
        from types import SimpleNamespace

        try:
            import grpc
            from google.protobuf import json_format
        except ImportError:
            raise WiringError(f"{self.name}: install sdd with its extra `grpc`") from None
        from .exchange import load_method

        handlers: dict[str, Any] = {}
        fake = self
        for name, operation in self.service.operations.items():
            contract = SimpleNamespace(
                proto=self.service.proto, proto_root=None, method=operation.method
            )
            method, classes = load_method(contract, self.wiring.directory)
            handlers["/" + operation.method] = (
                name,
                method,
                classes[method.input_type.full_name],
                classes[method.output_type.full_name],
            )

        class Handler(grpc.GenericRpcHandler):
            def service(self, details: Any) -> Any:
                known = handlers.get(details.method)
                if known is None:
                    fake.record(None, details.method)
                    return None
                name, method, asked, given = known

                def messages(request: Any, context: Any) -> Any:
                    sent = [
                        json_format.MessageToDict(one, preserving_proto_field_name=True)
                        for one in (request if method.client_streaming else [request])
                    ]
                    body = sent if method.client_streaming else sent[0]
                    answer = fake.record(name, details.method, body)
                    metadata = answer.get("metadata") or {}
                    context.set_trailing_metadata(
                        [(k.lower(), str(v)) for k, v in metadata.items()]
                    )
                    if answer.get("status", "OK") != "OK":
                        code = getattr(grpc.StatusCode, answer["status"])
                        context.abort(code, str(answer.get("message", "")))
                    response = answer.get("response", [] if method.server_streaming else {})
                    for one in response if isinstance(response, list) else [response]:
                        yield json_format.ParseDict(one, given())

                def single(request: Any, context: Any) -> Any:
                    return next(messages(request, context))

                shape = ("stream" if method.client_streaming else "unary") + (
                    "_stream" if method.server_streaming else "_unary"
                )
                return getattr(grpc, f"{shape}_rpc_method_handler")(
                    messages if method.server_streaming else single,
                    request_deserializer=asked.FromString,
                    response_serializer=given.SerializeToString,
                )

        self.server = grpc.server(futures.ThreadPoolExecutor(max_workers=8))
        self.server.add_generic_rpc_handlers((Handler(),))
        self.port = self.server.add_insecure_port(f"{LOCAL}:0")
        self.direct = self.address
        self.server.start()

    def stop(self) -> None:
        self.server.stop(None)


class FakeSmtp(Fake):
    """A mail server: each message is the operation `send`."""

    @property
    def address(self) -> str:
        return f"smtp://{LOCAL}:{self.port}"

    def start(self) -> None:
        self.server = socket.create_server((LOCAL, 0))
        self.port = self.server.getsockname()[1]
        self.direct = self.address
        threading.Thread(target=self._accept, daemon=True).start()

    def stop(self) -> None:
        self.server.close()

    def _accept(self) -> None:
        while True:
            try:
                client, _ = self.server.accept()
            except OSError:
                return
            threading.Thread(target=self._talk, args=(client,), daemon=True).start()

    def _talk(self, client: socket.socket) -> None:
        with client, client.makefile("rwb", buffering=0) as stream:
            stream.write(b"220 sdd\r\n")
            while line := stream.readline():
                word = line.split(b" ")[0].strip().upper()
                if word == b"DATA":
                    stream.write(b"354 go on\r\n")
                    lines = []
                    while (text := stream.readline()) and text != b".\r\n":
                        lines.append(text.removeprefix(b".") if text[:2] == b".." else text)
                    message = b"".join(lines).decode("utf-8", "replace")
                    with self.lock:
                        sent = {"operation": "send", "request": "a message", "body": message}
                        self.seen.append(sent)
                stream.write(b"221 bye\r\n" if word == b"QUIT" else b"250 ok\r\n")
                if word == b"QUIT":
                    return


# --- real services --------------------------------------------------------------


class Proxy:
    """Passes a connection on, and knows if something went through it."""

    def __init__(
        self, host: str, port: int, greet: Callable[[socket.socket], bytes] = lambda client: b""
    ) -> None:
        self.target = (host, port)
        self.greet = greet
        """Reads the start of a connection; gives what to send instead."""
        self.server = socket.create_server((LOCAL, 0))
        self.port = self.server.getsockname()[1]
        self.passed = 0
        self.clients: set[socket.socket] = set()
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self) -> None:
        while True:
            try:
                client, _ = self.server.accept()
            except OSError:
                return
            threading.Thread(target=self._connect, args=(client,), daemon=True).start()

    def _connect(self, client: socket.socket) -> None:
        try:
            start = self.greet(client)
            target = socket.create_connection(self.target)
            target.sendall(start)
        except OSError:
            client.close()
            return
        self.passed += 1
        self.clients.add(client)
        for source, sink in ((client, target), (target, client)):
            threading.Thread(target=self._pass, args=(source, sink), daemon=True).start()

    def _pass(self, source: socket.socket, sink: socket.socket) -> None:
        try:
            while data := source.recv(65536):
                if source in self.clients:
                    self.passed += 1
                sink.sendall(data)
        except OSError:
            pass
        for one in (source, sink):
            try:
                one.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def close(self) -> None:
        self.server.close()


def table_changes(before: Mapping[str, Counter], after: Mapping[str, Counter]) -> list[TableChange]:
    """Rows are compared as text: a changed row is one that went and one that came."""
    found = []
    for table in sorted({*before, *after}):
        old, new = before.get(table, Counter()), after.get(table, Counter())
        gone, came = (old - new).total(), (new - old).total()
        if gone or came:
            found.append(TableChange(table, came - gone, min(gone, came)))
    return found


class Real(Backend):
    """A real server behind a proxy. `look` gives its content."""

    scheme = "tcp"
    end = signal.SIGINT
    """The signal that stops it at once, and in order."""

    def __init__(self, name: str, service: Service, wiring: Wiring) -> None:
        super().__init__(name, service, wiring)
        self.process: subprocess.Popen[bytes] | None = None
        self.holder: tempfile.TemporaryDirectory[str] | None = None
        self.log: Path | None = None

    @property
    def address(self) -> str:
        return self._url(LOCAL, self.port)

    def _url(self, host: str, port: int) -> str:
        return f"{self.scheme}://{host}:{port}"

    def _run(self, words: list[str], port: int, directory: Path | None = None) -> None:
        """Start a server; without `directory`, in an empty one of its own."""
        assert self.holder is not None
        self.log = Path(self.holder.name) / "log"
        with self.log.open("wb") as log:
            self.process = subprocess.Popen(
                words,
                cwd=directory or self.holder.name,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=log,
                start_new_session=True,
            )
        deadline = time.monotonic() + START_SECONDS
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                break
            try:
                socket.create_connection((LOCAL, port), timeout=1).close()
                return
            except OSError:
                time.sleep(0.05)
        text = self.log.read_text(errors="replace")[-2000:]
        raise WiringError(f"{self.name} did not start ({shlex.join(words)}):\n{text}")

    def start(self) -> None:
        self.holder = tempfile.TemporaryDirectory(prefix=f"sdd-{self.name}-")
        port = free_port()
        self.launch(port)
        self.direct = self._url(LOCAL, port)
        self.proxy = Proxy(LOCAL, port)
        self.port = self.proxy.port
        self.prepare()

    def launch(self, port: int) -> None:
        raise NotImplementedError

    def prepare(self) -> None:
        pass

    def stop(self) -> None:
        if getattr(self, "proxy", None):
            self.proxy.close()
        self.halt()

    def halt(self) -> None:
        if self.process is not None and self.process.poll() is None:
            os.killpg(self.process.pid, self.end)
            try:
                self.process.wait(10)
            except subprocess.TimeoutExpired:
                os.killpg(self.process.pid, signal.SIGKILL)
        if self.holder is not None:
            self.holder.cleanup()

    def look(self) -> Any:
        raise NotImplementedError

    def compare(self, before: Any, after: Any) -> Effects:
        return Effects(db=table_changes(before, after))

    def before(self, directory: str | None) -> Any:
        return self.proxy.passed, self.look()

    def after(self, state: Any, directory: str | None) -> Effects:
        passed, before = state
        if self.proxy.passed == passed:
            return Effects()  # nothing went to it
        return self.compare(before, self.look())


def _exactly(source: socket.socket, size: int) -> bytes:
    data = b""
    while len(data) < size:
        more = source.recv(size - len(data))
        if not more:
            raise OSError("the connection ended")
        data += more
    return data


class PostgresServer:
    """The server of the session. Every set has a database in it."""

    def __init__(self, name: str, service: Service, wiring: Wiring) -> None:
        self.name = name
        self.lock = threading.Lock()
        self.made = 0
        self.runner: Postgres | None = None
        self.template = f"sdd_{os.urandom(4).hex()}"
        if service.url:
            self.url = service.url
        else:
            self.runner = Postgres(name, service, wiring)
            self.url = self.runner.launch_server()
        source = urllib.parse.urlsplit(self.url).path.lstrip("/") or "postgres"
        self.psql(f'CREATE DATABASE "{self.template}" TEMPLATE "{source}"', "postgres")
        if service.schema_file:
            path = wiring.directory / service.schema_file
            self.psql(path.read_text(encoding="utf-8"), self.template)
        self.first_tables = self.tables(self.template)
        dumped = subprocess.run(
            ["pg_dump", "--data-only", "--inserts", self.at(self.template)],
            capture_output=True,
            text=True,
        )
        if dumped.returncode:
            raise WiringError(f"{name}: pg_dump: {dumped.stderr.strip()}")
        self.first_rows = "\n".join(
            line for line in dumped.stdout.split("\n") if not line.startswith("\\")
        )

    def at(self, database: str) -> str:
        return urllib.parse.urlsplit(self.url)._replace(path=f"/{database}").geturl()

    def psql(self, sql: str, database: str, check: bool = True) -> str | None:
        words = ["psql", self.at(database), "-XqAt", "-v", "ON_ERROR_STOP=1", "-f", "-"]
        try:
            done = subprocess.run(words, input=sql, capture_output=True, text=True)
        except FileNotFoundError:
            raise WiringError(f"{self.name}: install `psql` (postgresql-client)") from None
        if done.returncode:
            if check:
                raise WiringError(f"{self.name}: psql: {done.stderr.strip()}")
            return None
        return done.stdout

    def copy(self, database: str) -> None:
        """A new database like the template. Only one copy can be made at a time."""
        with self.lock:
            self.psql(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)', "postgres")
            self.psql(f'CREATE DATABASE "{database}" TEMPLATE "{self.template}"', "postgres")

    def refill(self, database: str) -> bool:
        """Give the tables their first rows again. False: there are other tables now."""
        if self.tables(database) != self.first_tables:
            return False
        if self.first_tables:
            names = ", ".join(self.first_tables)
            self.psql(
                f"BEGIN; TRUNCATE {names} RESTART IDENTITY; "
                f"SET session_replication_role = replica;\n{self.first_rows}\nCOMMIT;",
                database,
            )
        return True

    def tables(self, database: str) -> list[str]:
        out = self.psql(
            "SELECT format('%I.%I', schemaname, tablename) FROM pg_tables "
            "WHERE schemaname NOT IN ('pg_catalog', 'information_schema') ORDER BY 1",
            database,
        )
        return (out or "").split("\n")[:-1]

    def stop(self) -> None:
        if self.runner is not None:
            Real.stop(self.runner)
            return
        for number in range(self.made):
            name = f"{self.template}_{number}"
            self.psql(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)', "postgres", check=False)
        self.psql(f'DROP DATABASE IF EXISTS "{self.template}"', "postgres", check=False)


class Postgres(Real):
    """Every table of every schema is compared, with the program `psql`."""

    server: PostgresServer

    def start(self) -> None:
        with self.server.lock:
            self.database = f"{self.server.template}_{self.server.made}"
            self.server.made += 1
        self.server.copy(self.database)
        self.direct = self.server.at(self.database)
        url = urllib.parse.urlsplit(self.direct)
        self.proxy = Proxy(url.hostname or LOCAL, url.port or 5432, self._greet)
        self.port = self.proxy.port
        self.used = 0

    @property
    def address(self) -> str:
        url = urllib.parse.urlsplit(self.direct)
        login, at, _ = url.netloc.rpartition("@")
        return url._replace(netloc=f"{login}{at}{LOCAL}:{self.port}", path="/app").geturl()

    def _greet(self, client: socket.socket) -> bytes:
        """A program always asks for the database `app`: give it the one of this set."""
        while True:
            size = int.from_bytes(_exactly(client, 4), "big")
            rest = _exactly(client, size - 4)
            code = int.from_bytes(rest[:4], "big")
            if code in (80877103, 80877104):  # it asks for encryption
                client.sendall(b"N")
                continue
            if code == 80877102:  # it cancels a query
                return size.to_bytes(4, "big") + rest
            words = rest[4:].split(b"\0")
            for i in range(0, len(words) - 1, 2):
                if words[i] == b"database":
                    words[i + 1] = self.database.encode()
            data = rest[:4] + b"\0".join(words)
            return (len(data) + 4).to_bytes(4, "big") + data

    def launch_server(self) -> str:
        self.holder = tempfile.TemporaryDirectory(prefix=f"sdd-{self.name}-")
        port = free_port()
        places = [*sorted(glob.glob("/usr/lib/postgresql/*/bin")), *os.get_exec_path()]
        folder = next((p for p in places if os.path.isfile(f"{p}/initdb")), None)
        if folder is None:
            raise WiringError(f"{self.name}: install PostgreSQL in the devcontainer, or give `url`")
        data = f"{self.holder.name}/data"
        words = ["-D", data, "-U", "sdd", "-A", "trust", "-E", "UTF8", "--no-sync"]
        made = subprocess.run([f"{folder}/initdb", *words], capture_output=True, text=True)
        if made.returncode:
            raise WiringError(f"{self.name}: initdb failed:\n{made.stderr}")
        options = ("-c", "fsync=off", "-c", "max_connections=500")
        options += ("-c", f"unix_socket_directories={self.holder.name}")
        self._run([f"{folder}/postgres", "-D", data, "-p", str(port), "-h", LOCAL, *options], port)
        url = f"postgresql://sdd@{LOCAL}:{port}/postgres"
        deadline = time.monotonic() + START_SECONDS
        while subprocess.run(["psql", url, "-c", "SELECT 1"], capture_output=True).returncode:
            if time.monotonic() > deadline:
                raise WiringError(f"{self.name}: PostgreSQL does not answer")
            time.sleep(0.05)
        return url

    def new_test(self) -> None:
        if self.proxy.passed != self.used or self.given:
            # A test process keeps its connections from one test to the next.
            if not self.server.refill(self.database):
                self.server.copy(self.database)
            self.used, self.given = self.proxy.passed, False

    def _psql(self, sql: str) -> str:
        return self.server.psql(sql, self.database) or ""

    def look(self) -> dict[str, Counter]:
        names = self.server.tables(self.database)
        # One query for each table, with a line between them that no row can be.
        mark = os.urandom(8).hex()
        sql = "".join(f"\\echo {mark}\nSELECT md5(t::text) FROM {name} AS t;\n" for name in names)
        out = self._psql(sql) if names else ""
        rows = [part.split("\n")[1:-1] for part in out.split(mark)[1:]]
        return {
            name.removeprefix("public."): Counter(found)
            for name, found in zip(names, rows, strict=True)
        }


EVENT_COMMANDS = ("PUBLISH", "SPUBLISH", "XADD")


class Redis(Real):
    """Redis tells every command that it runs (MONITOR), also those in scripts."""

    scheme = "redis"

    def launch(self, port: int) -> None:
        program = shutil.which("redis-server") or shutil.which("valkey-server")
        if program is None:
            raise WiringError(f"{self.name}: install redis-server in the devcontainer, or give url")
        options = ("--port", str(port), "--bind", LOCAL, "--save", "", "--appendonly", "no")
        self._run([program, *options], port)

    def prepare(self) -> None:
        url = urllib.parse.urlsplit(self.direct)
        self.server = (url.hostname or LOCAL, url.port or 6379)
        self.control = self._connect()
        self.writes: dict[str, tuple[int, int, int]] = {}
        for command in self._ask("COMMAND"):
            name, _, flags, first, last, step = command[:6]
            if "write" in [f.decode() if isinstance(f, bytes) else f for f in flags]:
                self.writes[name.decode().upper()] = (first, last, step)
        self.seen: list[list[str]] = []
        self.first = 0
        self.changed = threading.Condition()
        monitor = self._connect()
        monitor.write(b"*1\r\n$7\r\nMONITOR\r\n")
        monitor.readline()
        threading.Thread(target=self._monitor, args=(monitor,), daemon=True).start()

    def _connect(self) -> Any:
        client = socket.create_connection(self.server).makefile("rwb", buffering=0)
        return client

    def _send(self, client: Any, *words: str) -> None:
        data = b"".join(b"$%d\r\n%b\r\n" % (len(w.encode()), w.encode()) for w in words)
        client.write(b"*%d\r\n%b" % (len(words), data))

    def _ask(self, *words: str) -> Any:
        self._send(self.control, *words)
        return _read_redis(self.control)

    def _monitor(self, stream: Any) -> None:
        for line in iter(stream.readline, b""):
            words = re.findall(r'"((?:[^"\\]|\\.)*)"', line.decode("utf-8", "replace"))
            with self.changed:
                self.seen.append([re.sub(r"\\(.)", r"\1", word) for word in words])
                self.changed.notify_all()

    def _so_far(self) -> int:
        """How much the server told, after everything that happened until now."""
        mark = os.urandom(8).hex()
        self._ask("ECHO", mark)
        with self.changed:
            if not self.changed.wait_for(lambda: ["ECHO", mark] in self.seen[-200:], 10):
                raise WiringError(f"{self.name}: Redis does not tell its commands")
            return len(self.seen)

    def new_test(self) -> None:
        self._ask("FLUSHALL")
        self.first = self._so_far()

    def received(self) -> list[dict[str, Any]]:
        until = self._so_far()
        return [
            {"event": words[1], "body": _readable(words[-1].encode())}
            for words in self.seen[self.first : until]
            if words and words[0].upper() in EVENT_COMMANDS
        ]

    def before(self, directory: str | None) -> int:
        return self._so_far()

    def after(self, state: int, directory: str | None) -> Effects:
        until = self._so_far()
        found = Effects()
        for words in self.seen[state:until]:
            name = words[0].upper() if words else ""
            if name in EVENT_COMMANDS:
                found.events.append(words[1])
            elif name in ("FLUSHALL", "FLUSHDB"):
                found.cache_invalidations.append("*")
            elif name in self.writes and name != "EXPIRE":
                first, last, step = self.writes[name]
                end = last if last >= 0 else len(words) + last
                keys = words[first : end + 1 : step or 1] if first else words[1:2]
                gone = name in ("DEL", "UNLINK", "GETDEL")
                (found.cache_invalidations if gone else found.cache_writes).extend(keys)
        return found


def _read_redis(stream: Any) -> Any:
    line = stream.readline()
    kind, rest = line[:1], line[1:].strip()
    if kind == b"$":
        size = int(rest)
        data = b""
        while size >= 0 and len(data) < size + 2:
            data += stream.read(size + 2 - len(data))
        return data[:-2] if size >= 0 else None
    if kind == b"*":
        return [_read_redis(stream) for _ in range(int(rest))]
    if kind == b"-":
        raise WiringError(f"Redis: {rest.decode()}")
    return int(rest) if kind == b":" else rest


class Other(Real):
    """Any other server: a command of the project prints what is in it."""

    end = signal.SIGTERM  # many programs ignore SIGINT, as sdd itself does here

    def launch(self, port: int) -> None:
        assert self.holder is not None and self.service.start
        values = {"port": port, "directory": self.holder.name}
        self._run(_words(self.service.start, values), port, self.wiring.directory)

    def launch_alone(self) -> None:
        """Without a proxy, for a fake that records the requests itself."""
        self.holder = tempfile.TemporaryDirectory(prefix=f"sdd-{self.name}-")
        port = free_port()
        self.direct = self._url(LOCAL, port)
        self.launch(port)

    def _url(self, host: str, port: int) -> str:
        return f"{host}:{port}"

    def look(self) -> dict[str, Any]:
        assert self.service.read
        host, _, port = self.direct.rpartition(":")
        values = {"address": self.direct, "host": host, "port": port}
        done = subprocess.run(
            _words(self.service.read, values),
            cwd=self.wiring.directory,
            capture_output=True,
            text=True,
        )
        try:
            found = json.loads(done.stdout) if done.returncode == 0 else None
        except ValueError:
            found = None
        if not isinstance(found, dict) or set(found) - {"db", "events", "cache"}:
            raise WiringError(
                f"{self.name}: `read` must print an object with db, events and cache:\n"
                + (done.stdout + done.stderr)[-2000:]
            )
        return found

    def compare(self, before: dict[str, Any], after: dict[str, Any]) -> Effects:
        def tables(state: dict[str, Any]) -> dict[str, Counter]:
            return {
                name: Counter(json.dumps(row, sort_keys=True) for row in rows)
                for name, rows in (state.get("db") or {}).items()
            }

        events = Counter(after.get("events") or []) - Counter(before.get("events") or [])
        old, new = before.get("cache") or {}, after.get("cache") or {}
        return Effects(
            db=table_changes(tables(before), tables(after)),
            events=list(events.elements()),
            cache_writes=[key for key in new if key not in old or old[key] != new[key]],
            cache_invalidations=[key for key in old if key not in new],
        )


def _words(command: str, values: Mapping[str, Any]) -> list[str]:
    for name, value in values.items():
        command = command.replace(f"{{{name}}}", str(value))
    return shlex.split(command)


class Sqlite(Backend):
    """A database in a file of the program's directory. Its path is the address."""

    @property
    def address(self) -> str:
        return self.service.path or ""

    @property
    def direct(self) -> str:  # type: ignore[override]
        return self.address

    def owns(self, address: str) -> bool:
        return False

    def owns_file(self, path: str) -> bool:
        """A path in the directory of the program: the database, or what SQLite puts beside it."""
        name = os.path.normpath(self.service.path or "")
        return path in (name, f"{name}-wal", f"{name}-shm", f"{name}-journal")

    def look(self, directory: str | None) -> dict[str, Counter]:
        path = Path(directory or ".") / (self.service.path or "")
        if not path.is_file():
            return {}
        # A copy: to read a database can change the files beside it.
        with tempfile.TemporaryDirectory() as tmp:
            for end in ("", "-wal", "-journal"):
                if Path(f"{path}{end}").is_file():
                    shutil.copy(f"{path}{end}", f"{tmp}/copy{end}")
            with sqlite3.connect(f"{tmp}/copy") as database:
                database.text_factory = bytes
                names = database.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table' "
                    "AND name NOT LIKE 'sqlite_%'"
                ).fetchall()
                found = {}
                for (name,) in names:
                    table = name.decode()
                    quoted = table.replace('"', '""')
                    rows = database.execute(f'SELECT * FROM "{quoted}"')
                    found[table] = Counter(map(repr, rows))
            database.close()
        return found

    def before(self, directory: str | None) -> dict[str, Counter]:
        return self.look(directory)

    def after(self, state: dict[str, Counter], directory: str | None) -> Effects:
        return Effects(db=table_changes(state, self.look(directory)))


class Outside(Backend):
    """A program that works outside the one that starts it. The observer sees it start."""

    def variables(self) -> dict[str, str]:
        return {}

    def owns(self, address: str) -> bool:
        return False


KINDS: dict[str | None, type[Backend]] = {
    "http": FakeHttp,
    "grpc": FakeGrpc,
    "smtp": FakeSmtp,
    "sqlite": Sqlite,
    "postgres": Postgres,
    "redis": Redis,
    "other": Other,
    None: Outside,
}


class Set:
    """The services of one running test."""

    def __init__(self, backends: dict[str, Backend]) -> None:
        self.backends = backends

    def variables(self) -> dict[str, str]:
        found: dict[str, str] = {}
        for backend in self.backends.values():
            found.update(backend.variables())
        return found

    def get(self, name: str) -> Backend:
        if name not in self.backends:
            known = ", ".join(self.backends) or "no services"
            raise WiringError(f"wiring.yaml has no service `{name}` (it has {known})")
        return self.backends[name]

    def activity(self) -> int:
        return sum(
            backend.proxy.passed if isinstance(backend, Real) else len(backend.seen)
            for backend in self.backends.values()
            if isinstance(backend, Real | Fake)
        )


class Pool:
    """Makes as many sets as there are tests that run at the same time."""

    def __init__(self, wiring: Wiring) -> None:
        self.wiring = wiring
        self.lock = threading.Lock()
        self.free: list[Set] = []
        self.every: list[Set] = []
        self.servers: dict[str, PostgresServer] = {}
        for name, service in wiring.services.items():
            if service.real == "postgres":
                self.servers[name] = PostgresServer(name, service, wiring)

    def lease(self) -> Set:
        with self.lock:
            found = self.free.pop() if self.free else None
        if found is None:
            backends = {}
            for name, service in self.wiring.services.items():
                backend = KINDS[service.fake or service.real](name, service, self.wiring)
                if isinstance(backend, Postgres):
                    backend.server = self.servers[name]
                backend.start()
                backends[name] = backend
            found = Set(backends)
            with self.lock:
                self.every.append(found)
        for backend in found.backends.values():
            backend.new_test()
        return found

    def give_back(self, used: Set) -> None:
        with self.lock:
            self.free.append(used)

    def close(self) -> None:
        for one in self.every:
            for backend in one.backends.values():
                backend.stop()
        for server in self.servers.values():
            server.stop()


class Front:
    """The addresses that the test processes know: one for each service, for all of them.

    Functions run in the test process, which got its addresses when it started. Each test
    process has a set of its own, so a connection goes on to the set of the process that made
    it: `find` tells which, from the address of the client.
    """

    def __init__(self, wiring: Wiring, find: Callable[[str], Set]) -> None:
        self.find = find
        self.doors: dict[str, socket.socket] = {}
        self.ports: dict[str, int] = {}
        for name, service in wiring.services.items():
            if (service.fake or service.real or "sqlite") != "sqlite":
                door = socket.create_server((LOCAL, 0))
                self.doors[name], self.ports[name] = door, door.getsockname()[1]
                threading.Thread(target=self._accept, args=(name, door), daemon=True).start()

    def owns(self, address: str) -> bool:
        place = address.partition(" ")[2]
        return any(place in (f"{LOCAL}:{p}", f"[::1]:{p}") for p in self.ports.values())

    def variables(self, some: Set) -> dict[str, str]:
        found: dict[str, str] = {}
        for name, backend in some.backends.items():
            if name in self.ports:
                address = backend.address.replace(f":{backend.port}", f":{self.ports[name]}")
                found |= backend.service.variables(address, LOCAL, self.ports[name])
            else:
                found |= backend.variables()
        return found

    def _accept(self, name: str, door: socket.socket) -> None:
        while True:
            try:
                client, (host, port) = door.accept()
            except OSError:
                return
            threading.Thread(target=self._connect, args=(name, client, port), daemon=True).start()

    def _connect(self, name: str, client: socket.socket, port: int) -> None:
        try:
            backend = self.find(f"{LOCAL}:{port}").backends[name]
            target = socket.create_connection((LOCAL, backend.port))
        except (OSError, LookupError) as exc:
            # The program gets a reset connection; this says why.
            reason = "no test process made it" if isinstance(exc, LookupError) else exc
            print(f"sdd: a connection to `{name}` was refused: {reason}", file=sys.stderr)
            client.close()
            return
        for source, sink in ((client, target), (target, client)):
            threading.Thread(target=pass_on, args=(source, sink), daemon=True).start()

    def close(self) -> None:
        for door in self.doors.values():
            door.close()


def pass_on(source: socket.socket, sink: socket.socket) -> None:
    try:
        while data := source.recv(65536):
            sink.sendall(data)
    except OSError:
        pass
    for one in (source, sink):
        try:
            one.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
