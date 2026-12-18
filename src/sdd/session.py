"""`sdd test`: runs the tests of a project, and sees what the tested code does.

The session starts the test command under an observer (observer.py). The test runtime of each
language talks to it through files in the directory $SDD_SESSION, because every language can
read and write a file:

    <number>/claimed   made by the one that asks (it must not exist), removed afterwards
    <number>/ask       a pipe: one request, as one line of JSON
    <number>/answer    a pipe: one answer, as one line of JSON

When a runtime opens `ask`, the trace shows it. So the session knows which process asked, and
at which moment of the trace: a runtime cannot be wrong about that.

The requests have `do` and `test`, a name for the running test:

    exchange   use an interface once
    prepare    put an input where the feature reads it, and start to look at the test process
    judge      what the feature did with it
    begin, end look at the test process between the two: it calls a function of the feature
    service    the address of a service, what it answers next, or what it received
    finish     the test ended: compare what happened with its requirements

Everything that the observed program does belongs to one use of one contract. docs/testing.md
tells users the rules; tests/test_session.py has an example of each.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .effects import Effects, Use, judge
from .exchange import (
    Exchange,
    Problem,
    command_environment,
    exchange,
    judge_answer,
    options_of,
    prepare,
    told,
    told_delivery,
)
from .files import Snapshot, changes, snapshot
from .loader import discover, load_spec
from .model import SideEffects, Spec
from .observer import MARKS, Event, Observer, why_not
from .services import LOCAL, Front, Outside, Pool, Set, Sqlite, free_port
from .wiring import Program, Wiring, WiringError

PLACES = 64
"""How many requests can wait for an answer at the same time."""
MARK_SECONDS = 20
TEMPORARY = ("/tmp", "/var/tmp", "/dev/shm")

# What a language writes for itself, whatever the program does.
OWN_FILES = re.compile(
    r"/tmp/hsperfdata_[^/]+(/.*)?"  # JVM: numbers for monitoring tools
    r"|/tmp/\.java_pid\d+.*|/tmp/\.attach_pid\d+"
    r"|/tmp/(clr-debug-pipe|dotnet-diagnostic)-.*|/tmp/\.dotnet(/.*)?"  # .NET: for debuggers
    r"|/dev/shm/(doublemapper_|\.dotnet).*"
    # .NET: the counts of `dotnet test --collect "Code Coverage"`
    r"|/tmp/CodeCoverage\.[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}\.b[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}"
    r"|.*/__pycache__(/.*)?"  # Python: compiled code
    r"|.*/go-build\d+/b\d+/testlog\.txt"  # Go: the files that a test reads, for its cache
)

PASSIVE = {"event", "file"}
"""sdd only looks at what these contracts describe; another contract did the work."""

NO_SESSION = "run the tests with `sdd test`: nobody saw what this test did"


def listens(process: int) -> set[str]:
    """The addresses of this computer where a process waits for connections."""
    sockets = set()
    for name in _listed(f"/proc/{process}/fd"):
        try:
            sockets.add(os.readlink(f"/proc/{process}/fd/{name}"))
        except OSError:
            continue
    found = set()
    for table, host, written in (
        ("tcp", "0100007F", LOCAL),
        ("tcp6", "0" * 24 + "01000000", "[::1]"),
        ("tcp6", "0" * 16 + "FFFF00000100007F", LOCAL),
    ):
        try:
            lines = Path(f"/proc/net/{table}").read_text().splitlines()[1:]
        except OSError:
            continue
        for words in map(str.split, lines):
            address, _, port = words[1].partition(":")
            if words[3] == "0A" and address == host and f"socket:[{words[9]}]" in sockets:
                found.add(f"tcp {written}:{int(port, 16)}")
    return found


RUNNER: set[str] = set()
"""Where the program that started `sdd test` listens: `dotnet test` talks to the process of the
tests. Only a connection that this process made before a function starts is the runner's."""

OUTPUT: set[str] = set()
"""The files where the output of the tests goes, as in `pytest > results.txt`. Printing is no side
effect, as with a terminal or a pipe. Code that opens such a file itself is seen."""


def output_files() -> set[str]:
    """The files of this process's standard output and error output."""
    found = set()
    for number in (1, 2):
        try:
            if stat.S_ISREG(os.fstat(number).st_mode):
                found.add(os.readlink(f"/proc/self/fd/{number}"))
        except OSError:
            continue
    return found


# --- looking at one use ---------------------------------------------------------


def top_names() -> set[str]:
    """The names in the temporary directories."""
    found = set()
    for place in TEMPORARY:
        try:
            found |= {f"{place}/{name}" for name in os.listdir(place)}
        except OSError:
            continue
    return found


def temporary_top(path: str) -> str | None:
    for place in TEMPORARY:
        if path.startswith(f"{place}/"):
            return f"{place}/{path.removeprefix(f'{place}/').split('/')[0]}"
    return None


def real(path: str) -> str:
    """The path without links; the last name can be a link that was made or deleted."""
    return os.path.join(os.path.realpath(os.path.dirname(path)), os.path.basename(path))


class Look:
    """What some code did since this object was made."""

    def __init__(
        self,
        observer: Observer,
        services: Set,
        roots: dict[str, str],
        private: str,
        process: int | None = None,
        front: Front | None = None,
    ) -> None:
        self.observer, self.services, self.front = observer, services, front
        self.roots = {prefix: os.path.realpath(root) for prefix, root in roots.items()}
        self.private = private
        """Files of sdd itself."""
        self.process = process
        """The test process, for a function; None: everything under the observer."""
        self.start = observer.number
        self.stop: int | None = None
        """For a function: after this event, only what it started is its own."""
        self.files = snapshot(self.roots)
        self.temporary = top_names()
        self.states = self._states()
        self.open = self._open_connections() if process is not None else []
        self.written = self._written_files() if process is not None else {}

    def _states(self) -> dict[str, Any]:
        directory = self.roots[""]
        return {n: b.before(directory) for n, b in self.services.backends.items()}

    def _open_connections(self) -> list[tuple[str, str]]:
        """Connections that the test process made before, and that the function can use."""
        sockets = set()
        for name in _listed(f"/proc/{self.process}/fd"):
            try:
                sockets.add(os.readlink(f"/proc/{self.process}/fd/{name}"))
            except OSError:
                continue
        found = []
        for event in list(self.observer.events):
            if event.kind == "connect" and event.group == self.process and event.words:
                server = self.observer.listeners.get(event.what)
                # The test runner talks to its own processes.
                runner = event.what in RUNNER or (server and server[1] != self.process)
                if event.words[0] in sockets and not runner:
                    found.append((event.what, event.words[0]))
        return found

    def _written_files(self) -> dict[str, tuple[int, int]]:
        """Other files that are open for writing already: no call shows that they change."""
        found = {}
        for name in _listed(f"/proc/{self.process}/fd"):
            try:
                path = os.readlink(f"/proc/{self.process}/fd/{name}")
                with open(f"/proc/{self.process}/fdinfo/{name}") as info:
                    flags = int(re.search(r"flags:\s*(\d+)", info.read())[1], 8)  # type: ignore[index]
                state = os.stat(path)
            except (OSError, TypeError):
                continue
            if (
                int(name) > 2
                and path not in OUTPUT
                and flags & os.O_ACCMODE
                and stat.S_ISREG(state.st_mode)
            ):
                if self._place(path) is None and not path.startswith(self.private):
                    found[path] = (state.st_size, state.st_mtime_ns)
        return found

    def _mine(self, event: Event) -> bool:
        if event.number <= self.start:
            return False
        if self.process is None:
            return True
        if self.stop is None or event.number <= self.stop:
            return event.group == self.process or self._started_here(event.group)
        if event.group == self.process:
            return self._born_here(event.task)  # a thread that the function started
        return self._started_here(event.group)

    def _started_here(self, process: int) -> bool:
        line = self.observer.ancestors(process)
        return any(p.number == self.process for p in line[1:]) and any(
            self._born_here(p.number) for p in line
        )

    def _born_here(self, task: int) -> bool:
        born = self.observer.born.get(task, 0)
        return self.start < born and (self.stop is None or born <= self.stop)

    def _place(self, path: str) -> str | None:
        """The name of a file in the directories that are compared."""
        # `~/` can be inside the directory, or around it: the closest one counts
        for prefix, root in sorted(self.roots.items(), key=lambda pair: -len(pair[1])):
            if path == root:
                return prefix or "."
            if path.startswith(root.rstrip("/") + "/"):
                return prefix + path.removeprefix(root.rstrip("/") + "/")
        return None

    def close(self) -> None:
        """The function returned."""
        self.stop = self.observer.number

    def result(self, ended: bool = False) -> Effects:
        """What happened since the start, or since the last result."""
        with self.observer.changed:
            events = [e for e in self.observer.events if self._mine(e)]
            first = self.start if not hasattr(self, "told") else self.told
            self.told = self.observer.number
        late = hasattr(self, "after")
        events = [e for e in events if e.number > first]
        effects = Effects()
        inside = self._outside_programs(events, effects)
        now = snapshot(self.roots)
        opened = {real(e.what) for e in events if e.kind in PATH_EVENTS}
        for place in (
            {self._place(path) for path in OUTPUT - opened} & self.files.keys() & now.keys()
        ):
            if place is not None:
                now[place] = self.files[place] if not late else self.after.get(place, now[place])
        if not late:
            self._changed_files(changes(self.files, now), effects)
        else:  # between two uses, a test can change files too: only those of the program count
            names = {self._place(real(e.what)) for e in events if e.kind in PATH_EVENTS}
            found = changes(self.after, now)
            mine = {a: [p for p in paths if _under(p, names)] for a, paths in found.items()}
            self._changed_files(mine, effects)
        self.after = now
        for event in events:
            if event.kind == "other":
                self._unexplained(effects, event, f"it called {_short(event.what)}")
            elif inside(event):
                continue
            elif event.kind == "connect":
                self._connection(effects, event)
            elif event.kind in PATH_EVENTS:
                self._path(effects, event, now)
        if not late:
            self._kept_open(effects)
        for name, backend in self.services.backends.items():
            if late and isinstance(backend, Sqlite) and not self._touches(backend, events):
                continue
            effects.add(backend.after(self.states[name], self.roots[""]))
        self.states = self._states()
        return effects

    def _touches(self, database: Sqlite, events: list[Event]) -> bool:
        places = (self._place(real(e.what)) for e in events if e.kind in PATH_EVENTS)
        return any(place and database.owns_file(place) for place in places)

    def _kept_open(self, effects: Effects) -> None:
        for address, _ in self.open:
            if not self._is_service(address):
                effects.unexplained.append(
                    f"it can use a connection to {address}, opened before; no service of "
                    "wiring.yaml has this address"
                )
        for path, before in self.written.items():
            if OWN_FILES.fullmatch(path):
                continue
            try:
                state = os.stat(path)
            except OSError:
                continue
            if (state.st_size, state.st_mtime_ns) != before:
                effects.unexplained.append(f"it wrote to {path}, opened before")

    def _changed_files(self, found: dict[str, list[str]], effects: Effects) -> None:
        databases = [b for b in self.services.backends.values() if isinstance(b, Sqlite)]
        for action, paths in found.items():
            for path in paths:
                if not any(d.owns_file(path) for d in databases) and not OWN_FILES.fullmatch(
                    f"/{path}"
                ):
                    effects.files.append((action, path))

    def _outside_programs(self, events: list[Event], effects: Effects) -> Callable[[Event], bool]:
        """Record the programs that are services; what they do elsewhere is their own matter."""
        services = [
            (name, backend.service)
            for name, backend in self.services.backends.items()
            if isinstance(backend, Outside)
        ]
        if not hasattr(self, "began"):
            self.began: dict[int, tuple[int, str]] = {}  # process -> (event number, program)

        def inside(event: Event) -> bool:
            since = event.number
            for process in self.observer.ancestors(event.group):
                if process.number in self.began and self.began[process.number][0] < since:
                    return True
                since = process.since
            return False

        for event in events:
            if event.kind != "start" or not services:
                continue
            name = os.path.basename(event.what)
            known = [(n, s) for n, s in services if s.program == name]
            if not known:
                continue
            if inside(event):  # docker starts docker-buildx, uv starts uv...
                continue
            self.began[event.group] = (event.number, name)
            for service, wired in known:
                operation = wired.operation_of(event.words[1:])
                if operation is not None:
                    effects.calls.append((service, operation))
                    break
            else:
                effects.unexplained.append(
                    f"it ran `{_short(shlex.join(event.words))}`, which is no operation of "
                    f"`{known[0][0]}` in wiring.yaml"
                )
        return inside

    def _is_service(self, address: str) -> bool:
        if self.front is not None and self.front.owns(address):
            return True
        return any(b.owns(address) for b in self.services.backends.values())

    def _connection(self, effects: Effects, event: Event) -> None:
        if self._is_service(event.what):
            return
        kind, _, place = event.what.partition(" ")
        host, _, port = place.rpartition(":")
        for same in (event.what, f"{kind} 0.0.0.0:{port}", f"{kind} [::]:{port}"):
            if same != event.what and host not in (LOCAL, "[::1]"):
                continue
            server = self.observer.listeners.get(same)
            # A server that the test made itself is not a part of the function.
            if server and (self.process is None or server[0] > self.start):
                return
        if kind == "udp" and port == "53":
            self._unexplained(effects, event, f"it asked the name server {host} for an address")
            return
        self._unexplained(
            effects, event, f"it connected to {event.what}, which is no service in wiring.yaml"
        )

    def _path(self, effects: Effects, event: Event, now: Snapshot) -> None:
        path = real(event.what)
        place = self._place(path)
        if place is not None:
            if re.match("[0-9]+$", self.files.get(place, "")) and event.kind == "write":
                self._unexplained(effects, event, f"it wrote to `{place}`, which is not a file")
            return
        if path.startswith(self.private) or OWN_FILES.fullmatch(path):
            return
        top = temporary_top(path)
        if top is not None and top not in self.temporary:
            if os.path.lexists(path):
                self._unexplained(effects, event, f"it left the temporary file {path}")
            return
        done = {"create": "created", "write": "wrote", "delete": "deleted"}[event.kind]
        self._unexplained(effects, event, f"it {done} {path}, outside its directory")

    def _unexplained(self, effects: Effects, event: Event, text: str) -> None:
        process = self.observer.processes.get(event.group)
        child = process and process.number not in (self.process, self.observer.root)
        effects.unexplained.append(text + (f" (in {process.name()})" if child and process else ""))


PATH_EVENTS = {"write", "create", "delete"}


def _listed(directory: str) -> list[str]:
    try:
        return os.listdir(directory)
    except OSError:
        return []


def _socket_at(address: str) -> str | None:
    """socket:[123] for the connection that comes from this local address."""
    host, _, port = address.rpartition(":")
    ends = f":{int(port):04X}"
    for table in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            with open(table) as lines:
                for line in lines:
                    parts = line.split()
                    if parts[1].endswith(ends) and parts[3] != "0A" and parts[9] != "0":
                        return f"socket:[{parts[9]}]"
        except OSError:
            continue
    return None


def _under(path: str, names: set[str | None]) -> bool:
    return any(
        name and (path.rstrip("/") == name or path.startswith(name.rstrip("/") + "/"))
        for name in names
    )


def _short(text: str) -> str:
    return text if len(text) <= 200 else text[:200] + "..."


# --- a server -------------------------------------------------------------------


class Server:
    """A program of wiring.yaml, that runs during one test."""

    def __init__(
        self,
        name: str,
        program: Program,
        directory: str,
        environment: Mapping[str, str],
        services: Set,
        private: str,
    ) -> None:
        self.name, self.program, self.directory, self.services = name, program, directory, services
        self.port = free_port()
        command = program.start
        values = {"{port}": str(self.port), "{directory}": directory}
        settings = dict(program.environment)
        for mark, value in values.items():
            command = command.replace(mark, value)
            settings = {k: v.replace(mark, value) for k, v in settings.items()}
        words = shlex.split(command)
        if "/" in words[0]:
            words[0] = os.path.abspath(words[0])
        self.environment = {**environment, **settings}
        if shutil.which(words[0], path=self.environment.get("PATH", os.defpath)) is None:
            raise WiringError(f"`{name}`: no program {words[0]}")
        self.observer = Observer(directory)
        self.look = Look(self.observer, services, {"": directory}, private)
        self.log = tempfile.TemporaryFile()
        self.process = subprocess.Popen(
            self.observer.command(words),
            cwd=directory,
            env=self.environment,
            stdin=subprocess.DEVNULL,
            stdout=self.log,
            stderr=self.log,
            start_new_session=True,
        )
        self._wait()
        self.startup = Effects(unexplained=self.look.result().unexplained)

    @property
    def url(self) -> str:
        return f"http://{LOCAL}:{self.port}"

    def _wait(self) -> None:
        deadline = time.monotonic() + self.program.timeout
        while time.monotonic() < deadline and self.process.poll() is None:
            try:
                socket.create_connection((LOCAL, self.port), timeout=1).close()
                self._idle()
                return
            except OSError:
                time.sleep(0.02)
        how = "ended" if self.process.poll() is not None else "did not listen on its {port}"
        self.stop()
        raise WiringError(f"`{self.name}` {how} when it started:\n{self.output()}")

    def output(self) -> str:
        self.log.seek(0)
        return self.log.read().decode("utf-8", "replace")[-3000:]

    def _idle(self, quiet: float = 0.05, longest: float = 2) -> None:
        """Wait until nothing happened for a while."""
        deadline = time.monotonic() + longest
        state, since = None, time.monotonic()
        while time.monotonic() < deadline:
            now = (self.observer.number, self.services.activity())
            if now != state:
                state, since = now, time.monotonic()
            elif time.monotonic() - since >= quiet:
                return
            time.sleep(0.01)

    def settle(self) -> None:
        """Let it finish what it does after its last answer."""
        self._idle(self.program.settle, max(self.program.settle * 10, 5))

    def stop(self) -> None:
        if self.process.poll() is None and self.observer.root is not None:
            _signal([self.observer.root], signal.SIGTERM)
            if not self.observer.wait_end(5):
                _signal([p.number for p in self.observer.running()], signal.SIGTERM)
                self.observer.wait_end(2)
        if self.process.poll() is None:
            _signal(list(self.observer.processes), signal.SIGKILL)
            try:
                os.killpg(self.process.pid, signal.SIGKILL)
            except OSError:
                pass
        self.process.wait()
        self.observer.close()


def _signal(processes: list[int], number: int) -> None:
    for process in processes:
        try:
            os.kill(process, number)
        except OSError:
            continue


# --- the running tests ----------------------------------------------------------


@dataclass
class Running:
    """One test, from its first request to its last."""

    name: str
    services: Set
    directory: str
    """Where programs run when the test gives no directory."""
    turn: bool = False
    """It holds the turn of the tests that cannot run beside each other."""
    process: int | None = None
    uses: list[Use] = field(default_factory=list)
    unseen: dict[str, str] = field(default_factory=dict)
    """contract -> why nobody saw what a use of it did"""
    problems: list[str] = field(default_factory=list)
    servers: dict[str, Server] = field(default_factory=dict)
    last: tuple[Look, Use] | None = None
    """The last use: what it does after its answer still belongs to it."""
    prepared: bool = False
    """The test chose answers, or has the address of a service."""
    using: threading.Lock = field(default_factory=threading.Lock)
    """The uses of one test take turns, or nobody could tell which one did what."""
    open: list[tuple[str, Look]] = field(default_factory=list)
    """The functions that run now."""


class Session:
    def __init__(self, wiring: Wiring) -> None:
        self.wiring = wiring
        self.pool = Pool(wiring)
        self._holder = tempfile.TemporaryDirectory(prefix="sdd-session-")
        self.directory = os.path.realpath(self._holder.name)
        self.observer: Observer | None = None
        self.tests: dict[str, Running] = {}
        self.making: dict[str, threading.Lock] = {}
        self.lock = threading.Lock()
        self.turns = threading.Condition()
        self.turn: dict[int, str] = {}  # test process -> the test that can call functions
        self._specs: dict[tuple[str, ...], dict[str, tuple[Path, Spec]]] = {}
        self.own: dict[int, Set] = {}
        """The services of each test process, for the functions that it calls."""
        self.front = Front(wiring, self._set_of_client)
        # Its addresses are the same in every test process: one set shows their form.
        self.first = self.pool.lease()
        self.pool.give_back(self.first)
        for number in range(PLACES):
            place = os.path.join(self.directory, str(number))
            os.mkdir(place)
            for name in (MARKS, "answer"):
                os.mkfifo(os.path.join(place, name))
            threading.Thread(target=self._listen, args=(place,), daemon=True).start()

    def environment(self) -> dict[str, str]:
        found = {"SDD_SESSION": self.directory, "PYTHONDONTWRITEBYTECODE": "1"}
        return {**found, **self.front.variables(self.first)}

    def close(self) -> None:
        for test in list(self.tests.values()):
            for server in test.servers.values():
                server.stop()
        self.front.close()
        self.pool.close()
        self._holder.cleanup()

    # requests

    def _listen(self, place: str) -> None:
        # Both ends are open here, so a runtime never waits for sdd, and never sees an end.
        asks = os.fdopen(os.open(os.path.join(place, MARKS), os.O_RDWR), "rb")
        answers = os.open(os.path.join(place, "answer"), os.O_RDWR)
        count = 0
        for line in asks:
            count += 1
            try:
                answer = self._answer(json.loads(line), os.path.join(place, MARKS), count)
            except (Problem, WiringError) as exc:
                answer = {"ok": False, "problem": str(exc)}
            except Exception as exc:  # the test must fail, not wait
                answer = {"ok": False, "problem": f"sdd failed: {type(exc).__name__}: {exc}"}
            data = (json.dumps(answer, ensure_ascii=False) + "\n").encode("utf-8", "replace")
            while data:
                data = data[os.write(answers, data) :]

    def _asker(self, path: str, count: int) -> int:
        """Wait until the trace reaches the request; give the process that made it."""
        assert self.observer is not None

        def seen() -> bool:
            return len(self.observer.marks.get(path, ())) >= count  # type: ignore[union-attr]

        if not self.observer.wait(seen, MARK_SECONDS):
            why = self.observer.broken or "it does not run under `sdd test`"
            raise Problem(f"sdd cannot see the test process: {why}")
        return self.observer.marks[path][count - 1][1]

    def _answer(self, asked: dict[str, Any], path: str, count: int) -> dict[str, Any]:
        step = asked["do"]
        process = self._asker(path, count)
        test = self._test(asked, process)
        return getattr(self, f"_do_{step}")(test, asked, process)

    def specs(self, paths: list[str]) -> dict[str, tuple[Path, Spec]]:
        key = tuple(paths)
        with self.lock:
            if key not in self._specs:
                loaded = [(path, load_spec(path)) for path in discover(map(Path, paths))]
                self._specs[key] = {spec.feature: (path, spec) for path, spec in loaded}
            return self._specs[key]

    def _contract(self, asked: Mapping[str, Any]) -> tuple[Path, Spec, str, Any]:
        feature, _, name = str(asked["contract"]).partition(":")
        path, spec = self.specs(asked["specs"])[feature]
        return path, spec, name, spec.contracts[name]

    # tests

    def _test(self, asked: Mapping[str, Any], process: int) -> Running:
        name = f"{process} {asked['test']}"
        with self.lock:
            making = self.making.setdefault(name, threading.Lock())
        with making:  # its first requests can come at the same moment
            with self.lock:
                if name in self.tests:
                    return self.tests[name]
            return self._new_test(name, asked, process)

    def _new_test(self, name: str, asked: Mapping[str, Any], process: int) -> Running:
        functions = self._calls_functions(asked)
        if functions:
            self._take_turn(name, process)
            services = self._own_set(process)
            for backend in services.backends.values():
                backend.new_test()
        else:
            services = self.pool.lease()
        directory = tempfile.mkdtemp(prefix="test-", dir=self._files())
        test = Running(name, services, directory, functions, process)
        with self.lock:
            self.tests[name] = test
        return test

    def _files(self) -> str:
        path = os.path.join(self.directory, "files")
        os.makedirs(path, exist_ok=True)
        return path

    def _calls_functions(self, asked: Mapping[str, Any]) -> bool:
        if asked["do"] in ("begin", "prepare"):
            return True
        requirements = asked.get("requirements") or []
        if asked["do"] == "service" and not requirements:
            return True  # it may call a function next, which needs these same services
        for ref in requirements:
            feature, _, name = ref.partition(":")
            spec = self.specs(asked["specs"])[feature][1]
            contract = spec.requirements[name].contract
            kind = spec.contracts[contract].kind if contract else "function"
            if kind not in ("cli", "http", "graphql", "grpc"):
                return True
        return False

    def _take_turn(self, name: str, process: int) -> None:
        """Nobody can tell apart two functions that run at the same time in one process."""
        with self.turns:
            self.turns.wait_for(lambda: process not in self.turn)
            self.turn[process] = name

    def _own_set(self, process: int) -> Set:
        with self.lock:
            found = self.own.get(process)
        if found is None:
            found = self.pool.lease()
            with self.lock:
                self.own[process] = found
        return found

    def _set_of_client(self, address: str) -> Set:
        """The services of the process that made a connection, from the address it came from."""
        assert self.observer is not None
        socket_name = _socket_at(address)

        # Not the last events only: under load, thousands come before this thread gets its turn.
        def seen() -> int | None:
            return self.observer.connections.get(socket_name)  # type: ignore[union-attr]

        if socket_name is None or not self.observer.wait(seen, MARK_SECONDS):
            raise LookupError(address)
        for process in self.observer.ancestors(seen()):  # type: ignore[arg-type]
            with self.lock:
                if process.number in self.own:
                    return self.own[process.number]
        raise LookupError(address)

    def _do_finish(self, test: Running, asked: dict[str, Any], process: int) -> dict[str, Any]:
        problems: list[str] = []
        try:
            for server in test.servers.values():
                server.settle()
            self._after_last(test)
            for server in test.servers.values():
                server.stop()
            self._after_last(test)
            problems = list(test.problems)
            proven, unproven = [], {}
            for ref in asked.get("requirements") or []:
                feature, _, name = ref.partition(":")
                _, spec = self.specs(asked["specs"])[feature]
                expected = spec.requirements[name].side_effects
                if expected is None:
                    continue
                found = self._judge(test, spec, name, expected)
                if isinstance(found, str):
                    unproven[ref] = found
                elif found.problems:
                    problems.append(
                        f"side effects do not match {name}:\n  - " + "\n  - ".join(found.problems)
                    )
                elif found.proven:
                    proven.append(ref)
                else:
                    unproven[ref] = "its tests show only failures, which did nothing"
            problems += self._unexplained(test, problems)
            if asked.get("denied"):
                for use in test.uses[-1:]:  # what came before is setup
                    found = judge(SideEffects(), [use])
                    if found.problems:
                        told = "\n  - ".join(found.problems)
                        problems.append(f"the refused call had side effects:\n  - {told}")
            return {"ok": True, "problems": problems, "proven": proven, "unproven": unproven}
        finally:
            for server in test.servers.values():
                if server.process.poll() is None:
                    server.stop()
            with self.lock:
                self.tests.pop(test.name, None)
                self.making.pop(test.name, None)
            if test.turn:
                assert test.process is not None
                with self.turns:
                    del self.turn[test.process]
                    self.turns.notify_all()
            else:
                self.pool.give_back(test.services)
            shutil.rmtree(test.directory, ignore_errors=True)

    def _judge(self, test: Running, spec: Spec, name: str, expected: SideEffects) -> Any:
        contract = spec.requirements[name].contract
        if (
            contract is None
            or spec.contracts[contract].kind == "file"
            and (spec.contracts[contract].direction == "written")
        ):
            passive = True
        else:
            passive = (
                spec.contracts[contract].kind == "event"
                and spec.contracts[contract].direction == "published"
            )
        key = f"{spec.feature}:{contract}"
        uses = [use for use in test.uses if passive or use.contract == key]
        reasons = [why for c, why in test.unseen.items() if passive or c == key]
        if reasons:
            return reasons[0]
        if not uses:
            return "no passing test of it used its contract while sdd looked"
        return judge(expected, uses)

    def _unexplained(self, test: Running, told: list[str]) -> list[str]:
        """What nobody can explain is a problem in every use, also in the setup of a test."""
        found = [
            f"`{use.contract.partition(':')[2]}`: unexplained: {one}"
            for use in test.uses
            for one in dict.fromkeys(use.effects.unexplained)
            if not any(one in text for text in told)
        ]
        return list(dict.fromkeys(found))

    def _after_last(self, test: Running) -> None:
        """Add to the last use what it did after its answer."""
        if test.last is not None:
            look, use = test.last
            use.effects.add(look.result())

    def _use(self, test: Running, asked: Mapping[str, Any], failed: bool, look: Look) -> None:
        use = Use(asked["contract"], failed, look.result())
        test.uses.append(use)
        test.last = (look, use)

    def _do_service(self, test: Running, asked: dict[str, Any], process: int) -> dict[str, Any]:
        backend = test.services.get(asked["service"])
        test.prepared = True
        if asked.get("operation"):
            backend.set_answers(asked["operation"], asked.get("answers") or [{}])
            return {"ok": True}
        if asked.get("received"):
            return {"ok": True, "received": backend.received()}
        backend.given = True
        return {"ok": True, "address": backend.direct}

    # functions: the test process does the work

    def _do_begin(self, test: Running, asked: dict[str, Any], process: int) -> dict[str, Any]:
        assert self.observer is not None
        if not test.turn:  # nothing told before that this test calls a function
            if self.wiring.services and (test.uses or test.prepared):
                raise Problem(
                    "this test is of an interface, and it calls a function: make two tests, or "
                    "link it to the requirement of the function"
                )
            self._take_turn(test.name, process)
            self.pool.give_back(test.services)
            test.turn, test.services = True, self._own_set(process)
            for backend in test.services.backends.values():
                backend.new_test()
        self._after_last(test)
        test.last = None
        options = asked.get("options") or {}
        roots = {"": options.get("directory") or test.directory}
        home = (asked.get("environ") or {}).get("HOME")
        if home and os.path.isdir(home) and home != os.environ.get("HOME"):
            roots["~/"] = home
        look = Look(self.observer, test.services, roots, self.directory, process, self.front)
        test.open.append((asked["contract"], look))
        return {"ok": True}

    def _do_end(self, test: Running, asked: dict[str, Any], process: int) -> dict[str, Any]:
        self._end(test, asked, bool(asked.get("failed")))
        return {"ok": True}

    def _end(self, test: Running, asked: Mapping[str, Any], failed: bool) -> None:
        # Functions that overlap do not always end in the opposite order.
        wanted = asked["contract"]
        at = max(i for i, (name, _) in enumerate(test.open) if name == wanted)
        contract, look = test.open.pop(at)
        look.close()
        if any(contract == outer for outer, _ in test.open):
            return  # it was called by another use of the same contract, which sees everything
        if test.open:
            test.uses.append(Use(contract, failed, look.result()))
        else:
            self._use(test, asked, failed, look)

    def _do_prepare(self, test: Running, asked: dict[str, Any], process: int) -> dict[str, Any]:
        path, spec, name, _ = self._contract(asked)
        options = asked.setdefault("options", {})
        options["directory"] = options.get("directory") or test.directory
        delivery = prepare(spec, name, asked.get("input") or {}, options_of(asked, path))
        self._do_begin(test, asked, process)
        return told_delivery(delivery)

    def _do_judge(self, test: Running, asked: dict[str, Any], process: int) -> dict[str, Any]:
        _, spec, name, _ = self._contract(asked)
        failed = asked.get("error") is not None or bool(asked.get("message"))
        self._end(test, asked, failed)
        return told(judge_answer(spec, name, asked))

    # interfaces: sdd does the work

    def _do_exchange(self, test: Running, asked: dict[str, Any], process: int) -> dict[str, Any]:
        with test.using:
            return self._exchange(test, asked)

    def _exchange(self, test: Running, asked: dict[str, Any]) -> dict[str, Any]:
        path, spec, name, contract = self._contract(asked)
        given = asked.get("input") or {}
        options = asked.setdefault("options", {})
        options["directory"] = os.path.abspath(options.get("directory") or test.directory)
        self._after_last(test)
        if contract.kind == "cli":
            return self._command(test, asked, given)
        if contract.kind in PASSIVE:
            return told(exchange(spec, name, given, options_of(asked, path)))
        server = self._server(test, asked)
        if server is None:
            test.unseen[asked["contract"]] = (
                "sdd did not start the server: describe it in the programs of wiring.yaml"
            )
            return told(exchange(spec, name, given, options_of(asked, path)))
        options["base_url"] = server.url
        before = Look(server.observer, test.services, {"": server.directory}, self.directory)
        try:
            result = exchange(spec, name, given, options_of(asked, path))
        except Problem as exc:
            output = server.output()
            raise Problem(f"{exc}\nthe server told:\n{output}" if output else str(exc)) from None
        self._use(test, asked, failure(contract, result), before)
        return told(result)

    def _command(
        self, test: Running, asked: dict[str, Any], given: Mapping[str, Any]
    ) -> dict[str, Any]:
        path, spec, name, contract = self._contract(asked)
        options = options_of(asked, path)
        environment = {"PYTHONDONTWRITEBYTECODE": "1", **test.services.variables()}
        environment |= options.environment
        home = {**environment, **given.get("environment", {})}.get("HOME")
        roots = {"": str(options.directory)}
        if home and os.path.isdir(home) and home != os.environ.get("HOME"):
            roots["~/"] = str(home)
        observer = Observer(str(options.directory))
        try:
            look = Look(observer, test.services, roots, self.directory)
            from dataclasses import replace

            options = replace(options, environment=environment, observer=observer)
            result = exchange(spec, name, given, options)
            if not observer.wait_end(MARK_SECONDS) or observer.broken:
                raise Problem(f"sdd cannot see what `{name}` did: {observer.broken}")
            self._use(test, asked, failure(contract, result), look)
            test.last = None  # it ended, with everything that it started
            return told(result)
        finally:
            observer.close()

    def _server(self, test: Running, asked: Mapping[str, Any]) -> Server | None:
        options = asked["options"]
        if options.get("base_url"):
            return None
        found = self.wiring.program_for(asked["contract"])
        if found is None:
            if os.environ.get("SDD_BASE_URL"):
                return None
            raise Problem(
                "sdd does not know which server to start: describe it in the programs of "
                "tests/wiring.yaml"
            )
        name, program = found
        if name not in test.servers:
            path, *_ = self._contract(asked)
            given = options_of(asked, path)
            environment = command_environment(
                {},
                options_of(
                    {
                        **asked,
                        "options": {
                            "environment": {
                                "PYTHONDONTWRITEBYTECODE": "1",
                                **test.services.variables(),
                                **given.environment,
                            }
                        },
                    },
                    path,
                ),
            )
            server = Server(
                name, program, options["directory"], environment, test.services, self.directory
            )
            test.servers[name] = server
            test.problems += [
                f"`{name}`, when it started: unexplained: {one}"
                for one in dict.fromkeys(server.startup.unexplained)
            ]
        return test.servers[name]


def failure(contract: Any, result: Exchange) -> bool:
    """If the interface refused the input, or could not do what was asked."""
    if result.error:
        return True
    outcome = result.outcome
    if contract.kind == "cli":
        return outcome != "0"
    if contract.kind == "http":
        return int(outcome) >= 400
    return outcome in ("error", "rejected") or contract.kind == "grpc" and outcome != "OK"


# --- the command ----------------------------------------------------------------

CHECK = """
import os, socket, subprocess, sys
open("created", "w").close()
s = socket.socket()
s.settimeout(1)
s.connect_ex(("127.0.0.1", 1))
subprocess.run(["true"])
"""


def cannot_observe() -> str | None:
    """Why nobody can see here what a program does: a small program is the proof."""
    if reason := why_not():
        return reason
    with tempfile.TemporaryDirectory() as tmp:
        try:
            observer = Observer(tmp)
            words = observer.command([sys.executable, "-c", CHECK])
        except (OSError, RuntimeError) as exc:
            return str(exc)
        done = subprocess.run(words, cwd=tmp, capture_output=True, text=True)
        observer.wait_end(10)
        observer.close()
        seen = {(e.kind, os.path.basename(e.what)) for e in observer.events}
    wanted = {("write", "created"), ("connect", "tcp 127.0.0.1:1"), ("start", "true")}
    if wanted <= seen and observer.broken is None:
        return None
    told = done.stderr.strip()[-500:] or f"it saw only {sorted(seen)}"
    return f"strace does not work here: {told}"


STRACE_TIME = 5
"""The seconds in which strace must tell that the tests ended."""


def _tests_lost(observer: Observer) -> bool:
    """The first process ended, and strace did not tell it."""
    with observer.changed:
        root = observer.root
        if root is None or not observer.processes[root].running:
            return False
    try:
        state = Path(f"/proc/{root}/stat").read_text().rpartition(")")[2].split()[0]
    except OSError:
        return True
    return state in ("Z", "X")


def run(command: list[str], wiring: Wiring) -> int:
    """Run the tests. The result is that of the test command."""
    reason = cannot_observe()
    if reason is not None:
        print(f"sdd: no side effects can be proven: {reason}", file=sys.stderr)
        return subprocess.run(command, env={**os.environ, "SDD_UNSEEN": reason}).returncode
    session = Session(wiring)
    RUNNER.update(listens(os.getppid()))
    OUTPUT.update(output_files())
    handler = signal.signal(signal.SIGINT, signal.SIG_IGN)  # the tests get it as well

    def pass_on(number: int, frame: object) -> None:
        """A test runner stops the tests: it knows this process only."""
        root = session.observer.root if session.observer else None
        _signal([root] if root else [], number)

    stops = {one: signal.signal(one, pass_on) for one in (signal.SIGTERM, signal.SIGQUIT)}
    try:
        session.observer = observer = Observer(os.getcwd(), talks_in=session.directory)
        process = subprocess.Popen(
            observer.command(command),
            env={**os.environ, **session.environment()},
            preexec_fn=lambda: signal.signal(signal.SIGINT, handler),
        )
        since = None  # when the tests ended and strace did not tell it
        while process.poll() is None:
            if not _tests_lost(observer):
                since = None
            elif since is None:
                since = time.monotonic()
            elif time.monotonic() - since > STRACE_TIME:
                process.kill()
                break
            if observer.wait(lambda: observer.left_behind() is not None, 0.2):
                # Build tools leave servers behind, to be fast the next time.
                if not observer.wait_end(1):
                    _signal([p.number for p in observer.running()], signal.SIGTERM)
                    if not observer.wait_end(3):
                        _signal([p.number for p in observer.running()], signal.SIGKILL)
                break
        code = process.wait()
        observer.close()
        if observer.root is not None and observer.processes[observer.root].running:
            left = [p.number for p in observer.processes.values() if p.running]
            _signal(left, signal.SIGKILL)
            print(
                "\nsdd: strace failed, so the tests did not run to their end: run them again",
                file=sys.stderr,
            )
            return 1
        if observer.broken:
            print(f"sdd: the observer failed: {observer.broken}", file=sys.stderr)
            return code or 1
        return 128 - code if code < 0 else code
    finally:
        signal.signal(signal.SIGINT, handler)
        for one, before in stops.items():
            signal.signal(one, before)
        session.close()
