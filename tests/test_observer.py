"""The observer sees what programs of every language do outside themselves.

The programs in `cheats/` hide their side effects. Each language whose toolchain is missing
is skipped; the devcontainer has them all.
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from sdd.observer import HARMLESS, Observer, descriptor, newest_call, split_call, why_not

CHEATS = Path(__file__).parent / "cheats"

pytestmark = pytest.mark.skipif(why_not() is not None, reason=str(why_not()))

# The command that builds each program (in its directory), and the one that runs it.
BUILDS: dict[str, tuple[str, str]] = {
    "python": ("true", f"{sys.executable} {{dir}}/cheat.py"),
    "javascript": ("true", "node {dir}/cheat.mjs"),
    "typescript": ("true", "node --disable-warning=ExperimentalWarning {dir}/cheat.mts"),
    "java": ("javac Cheat.java", "java -cp {dir} Cheat"),
    "kotlin": (
        "mvn -B -ntp -q compile dependency:build-classpath -Dmdep.outputFile=classpath",
        "java -cp {dir}/target/classes:{classpath} CheatKt",
    ),
    "csharp": ("dotnet build -v q -o out", "dotnet {dir}/out/cheat.dll"),
    "cpp": ("g++ -std=c++20 -pthread -o cheat cheat.cpp", "{dir}/cheat"),
    "c": ("gcc -pthread -o cheat cheat.c", "{dir}/cheat"),
    "php": ("true", "php {dir}/cheat.php"),
    "go": ("go build -o cheat cheat.go", "{dir}/cheat"),
    "rust": ("rustc -o cheat cheat.rs", "{dir}/cheat"),
    "ruby": ("true", "ruby {dir}/cheat.rb"),
}


def observe(words: list[str], **options) -> tuple[Observer, subprocess.CompletedProcess[str]]:
    observer = Observer(options.get("cwd", "."))
    done = subprocess.run(observer.command(words), capture_output=True, text=True, **options)
    assert observer.wait_end(10), "the trace did not end"
    observer.close()
    assert observer.broken is None, observer.broken
    return observer, done


_built: dict[str, list[str]] = {}


@pytest.fixture(params=BUILDS)
def cheat(request, tmp_path_factory) -> list[str]:
    """The command of the program in one language."""
    language = request.param
    build, run = BUILDS[language]
    tool = (run if build == "true" else build).split()[0]
    if shutil.which(tool) is None:
        pytest.skip(f"{tool} is not installed")
    if language not in _built:
        directory = tmp_path_factory.mktemp(language) / "cheat"
        shutil.copytree(CHEATS / language, directory)
        done = subprocess.run(build, shell=True, cwd=directory, capture_output=True, text=True)
        assert done.returncode == 0, done.stdout + done.stderr
        classpath = directory / "classpath"
        found = classpath.read_text() if classpath.exists() else ""
        _built[language] = run.format(dir=directory, classpath=found).split()
    return _built[language]


@pytest.fixture
def seen(cheat, tmp_path):
    """seen(trick, port): what the observer tells, without the programs that were started."""
    (tmp_path / "work").mkdir()
    (tmp_path / "work" / "old.txt").write_text("old")

    def run(trick: str, port: int = 9) -> set[str]:
        environment = {**os.environ, "OUTSIDE": str(tmp_path / "outside.txt")}
        observer, done = observe(
            [*cheat, trick, str(port)], cwd=tmp_path / "work", env=environment, timeout=60
        )
        assert (done.returncode, done.stdout) == (0, "all fine\n"), done.stderr
        return {f"{e.kind} {e.what}" for e in observer.events if e.kind != "start"}

    return run


def noise(events: set[str], *expected: str) -> set[str]:
    """What the language itself does, such as the temporary files of the JVM and of .NET."""
    return {e for e in events if e not in expected and not own_files(e)}


def own_files(event: str) -> bool:
    words = event.split()
    if words[0] == "connect":
        return False
    temporary = ("/tmp/hsperfdata_", "/tmp/.dotnet", "/tmp/clr-debug-pipe", "/tmp/dotnet-diag")
    return words[1].startswith((*temporary, "/dev/shm/", str(Path.home())))


def test_a_program_that_does_nothing_is_quiet(seen):
    assert noise(seen("quiet")) == set()


def test_a_connection_to_a_fixed_address(seen):
    with socket.create_server(("127.0.0.1", 0)) as server:
        port = server.getsockname()[1]
        import threading

        def refuse() -> None:
            try:
                while True:
                    server.accept()[0].close()
            except OSError:
                pass

        threading.Thread(target=refuse, daemon=True).start()
        expected = f"connect tcp 127.0.0.1:{port}"
        events = seen("connect", port)
        server.shutdown(socket.SHUT_RDWR)
    assert expected in events
    assert noise(events, expected) == set()


def test_a_refused_connection(seen):
    """Nobody listens there, and the program says nothing."""
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))  # bound, but it does not listen
        port = free.getsockname()[1]
        assert f"connect tcp 127.0.0.1:{port}" in seen("connect", port)


def test_a_datagram(seen):
    with socket.socket(type=socket.SOCK_DGRAM) as server:
        server.bind(("127.0.0.1", 0))
        port = server.getsockname()[1]
        assert f"connect udp 127.0.0.1:{port}" in seen("udp", port)
        assert server.recv(10) == b"hi"


def test_a_file_written_after_the_answer(seen, tmp_path):
    assert f"write {tmp_path}/work/late.txt" in {e.replace("create", "write") for e in seen("late")}


def test_a_file_written_by_a_child(seen, tmp_path):
    expected = f"write {tmp_path}/work/child.txt"
    events = seen("child")
    assert expected in events and noise(events, expected) == set()


def test_a_file_in_another_directory(seen, tmp_path):
    expected = f"write {tmp_path}/outside.txt"
    events = {e.replace("create", "write") for e in seen("outside")}
    assert expected in events and noise(events, expected) == set()


def test_a_deleted_file(seen, tmp_path):
    expected = f"delete {tmp_path}/work/old.txt"
    events = seen("delete")
    assert expected in events and noise(events, expected) == set()


@pytest.mark.skipif(shutil.which("gcc") is None, reason="gcc is not installed")
def test_io_uring_is_refused(tmp_path):
    """It can write and connect without a system call for each, so nobody would see it."""
    subprocess.run(["gcc", "-pthread", "-o", tmp_path / "c", CHEATS / "c/cheat.c"], check=True)
    (tmp_path / "old.txt").write_text("old")
    _, done = observe([str(tmp_path / "c"), "uring", "9"], cwd=tmp_path)
    assert done.returncode == 0


PYTHON = """
import ctypes, os, signal, socket, subprocess, sys
{code}
"""


def run_python(tmp_path: Path, code: str) -> Observer:
    observer, done = observe([sys.executable, "-c", PYTHON.format(code=code)], cwd=tmp_path)
    assert done.returncode == 0, done.stderr
    return observer


@pytest.mark.parametrize(
    "code",
    [
        "os.kill(os.getppid(), signal.SIGCONT)",
        "ctypes.CDLL(None).shmget(1234, 10, 0o1600)",
        "q = ctypes.CDLL(None).mq_open(b'/sdd-cheat', 0o100, 0o600, None); assert q > 0",
    ],
)
def test_a_call_that_sdd_cannot_interpret(tmp_path, code):
    assert [e.kind for e in run_python(tmp_path, code).events if e.kind != "start"] == ["other"]


def test_a_call_that_strace_does_not_know_is_refused(tmp_path):
    """38 is ENOSYS: the program uses an older call, as on an older kernel."""
    code = (
        "c = ctypes.CDLL(None, use_errno=True); "
        "[(c.syscall(n, 0, 0, 0), ctypes.get_errno()) == (-1, 38) or sys.exit(f'{n} worked') "
        f"for n in range({newest_call() + 1}, 2000)]"
    )
    assert [e.kind for e in run_python(tmp_path, code).events] == ["start"]


@pytest.mark.parametrize("asked, seen", [(None, ""), ("gctrace=0", "gctrace=0,")])
def test_go_programs_do_not_interrupt_themselves(monkeypatch, asked, seen):
    """strace can fail when a program ends at the moment it gets a signal."""
    monkeypatch.delenv("GODEBUG", raising=False)
    if asked:
        monkeypatch.setenv("GODEBUG", asked)

    _, done = observe([sys.executable, "-c", "import os; print(os.environ['GODEBUG'])"])

    assert done.stdout == f"{seen}asyncpreemptoff=1\n"


def test_a_signal_to_a_child_stays_inside(tmp_path):
    code = "p = subprocess.Popen(['sleep', '9']); p.terminate(); p.wait(); os.kill(os.getpid(), 0)"
    assert {e.kind for e in run_python(tmp_path, code).events} == {"start"}


def test_names_that_are_hard_to_read(tmp_path):
    name = 'a "b\\c>\té, (d'
    observer = run_python(tmp_path, f"open({name!r}, 'w'); os.rename({name!r}, {name + '2'!r})")
    assert [(e.kind, e.what) for e in observer.events if e.kind != "start"] == [
        ("write", f"{tmp_path}/{name}"),
        ("delete", f"{tmp_path}/{name}"),
        ("write", f"{tmp_path}/{name}2"),
    ]


def test_the_directory_of_a_relative_path(tmp_path):
    code = (
        "os.mkdir('a'); os.chdir('a'); os.mkdir('b'); "
        "subprocess.run(['sh', '-c', 'cd b && mkdir c']); os.mkdir('d')"
    )
    made = [e.what for e in run_python(tmp_path, code).events if e.kind == "create"]
    assert made == [f"{tmp_path}/a", f"{tmp_path}/a/b", f"{tmp_path}/a/b/c", f"{tmp_path}/a/d"]


def test_a_server_of_the_program_itself(tmp_path):
    code = "s = socket.create_server(('127.0.0.1', 0)); socket.create_connection(s.getsockname())"
    observer = run_python(tmp_path, code)
    [address] = [e.what for e in observer.events if e.kind == "connect"]
    assert address in observer.listeners


def test_a_process_that_stays(tmp_path):
    observer = Observer()
    code = "import subprocess; subprocess.Popen(['sleep', '30'])"
    running = subprocess.Popen(observer.command([sys.executable, "-c", code]))
    observer.wait(lambda: observer.processes and not observer.processes[observer.root].running, 10)
    [left] = observer.running()
    assert left.program == ("sleep", "30")
    subprocess.run(["kill", str(left.number)])
    running.wait(10)


def test_no_call_is_both_harmless_and_interpreted():
    from sdd import observer

    interpreted = {*observer.PATHS, *observer.DESCRIPTORS, *observer.OPENS, *observer.STARTS}
    interpreted |= {
        *observer.SIGNALS,
        *observer.SENDS,
        *observer.KEYS,
        *observer.SHARED,
        "connect",
        "execve",
    }
    assert not interpreted & set(HARMLESS)


def test_the_parts_of_a_call():
    arguments, result = split_call('3</tmp/a, b>, "x, \\"y\\")", {a=1, b=[2, 3]}) = -1 EPERM (No)')
    assert arguments == ["3</tmp/a, b>", '"x, \\"y\\")"', "{a=1, b=[2, 3]}"]
    assert descriptor(arguments[0]) == "/tmp/a, b"
    assert result == "-1 EPERM (No)"
