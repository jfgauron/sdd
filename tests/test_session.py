"""`sdd test` on small projects whose programs do more than their spec says, or less."""

from __future__ import annotations

import os
import shutil
import signal
import socket
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

from sdd.observer import why_not

pytestmark = pytest.mark.skipif(why_not() is not None, reason=str(why_not()))

SPEC = """
spec_version: 1
feature: demo
title: Demo
summary: A demo.
errors:
  ERR-001: {{ title: Refused, code: REFUSED, when: It is refused., http_status: 409 }}
contracts:
{contract}
requirements:
  FR-001:
    title: Do it
    description: It is done.
    contract: do_it
    scenarios: [{{ given: a thing, when: it is done, then: it is done }}]
    side_effects: {effects}
    errors: [ERR-001]
"""

COMMAND = """
  do_it:
    kind: cli
    description: Does it.
    command: {python} {tmp}/tool.py
    arguments: {{ what: {{ type: string }} }}
    outcomes:
      0: {{}}
      1: {{ errors: [ERR-001] }}
"""

SERVER = """
  do_it:
    kind: http
    description: Does it.
    endpoint: POST /do
    outcomes:
      200: {{}}
      409: {{ errors: [ERR-001] }}
"""

FUNCTION = """
  do_it:
    kind: function
    description: Does it.
    target: code_under_test:do_it
    input: {{ type: object }}
    raises: [ERR-001]
"""

HTTP_TOOL = """
import http.server, os, sys, threading, time, urllib.request

def act():
{act}

def late():
{late}

class Handler(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        status = act() or 200
        self.send_response(status)
        self.send_header("Content-Length", "0")
        self.end_headers()
        threading.Thread(target=late).start()
    def log_message(self, *args): pass

http.server.ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), Handler).serve_forever()
"""

ONE_TEST = """
import pytest
@pytest.mark.spec("FR-001")
def test_it(sdd_contract):
    sdd_contract("do_it")({given}).expect({outcome})
"""

BILLING = """
services:
  billing:
    fake: http
    env: BILLING_URL
    operations:
      charge: { request: "POST /charges/{id}", answer: { status: 201, body: { ok: true } } }
"""

PROGRAM = """
programs:
  server: {{ start: "{python} {tmp}/tool.py {{port}}" }}
"""

CALL = "urllib.request.urlopen(os.environ['BILLING_URL'] + '/charges/7', data=b'x')"
CHARGE = "{ external_calls: [{ service: billing, operation: charge }] }"


class Result:
    def __init__(self, done: subprocess.CompletedProcess[str]) -> None:
        self.code, self.text = done.returncode, done.stdout + done.stderr

    def passes(self) -> None:
        assert self.code == 0, self.text
        assert "demo: " in self.text, self.text
        assert "unproven" not in self.text and "missing  FR" not in self.text, self.text

    def fails(self, *texts: str) -> None:
        assert self.code != 0, self.text
        self.tells(*texts)

    def tells(self, *texts: str) -> None:
        for text in texts:
            assert text in self.text, self.text


@pytest.fixture
def project(tmp_path):
    """Writes a project and runs its tests."""

    def run(
        contract: str = COMMAND,
        effects: str = "{}",
        tool: str = "",
        test: str | None = None,
        wiring: str = "",
        session: bool | str = True,
        given: str = "{}",
        outcome: object = 0,
        options: tuple[str, ...] = (),
    ) -> Result:
        values = {"python": sys.executable, "tmp": tmp_path}
        (tmp_path / "spec").mkdir(exist_ok=True)
        (tmp_path / "tests").mkdir(exist_ok=True)
        spec = SPEC.format(contract=contract.format(**values), effects=effects)
        (tmp_path / "spec" / "demo.spec.yaml").write_text(spec)
        name = "code_under_test.py" if contract == FUNCTION else "tool.py"
        (tmp_path / name).write_text(
            "import os, socket, subprocess, sys, threading, time, urllib.request\n"
            + textwrap.dedent(tool)
        )
        text = test or ONE_TEST.format(given=given, outcome=repr(outcome))
        (tmp_path / "tests" / "test_demo.py").write_text(textwrap.dedent(text))
        (tmp_path / "tests" / "wiring.yaml").write_text(
            wiring.replace("{{", "{")
            .replace("}}", "}")
            .replace("{python}", sys.executable)
            .replace("{tmp}", str(tmp_path))
        )
        (tmp_path / "pytest.ini").write_text(
            "[pytest]\nsdd_specs = spec\nsdd_strict = false\npythonpath = .\n"
        )
        words = [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-q", *options]
        if session == "pytest":
            pass
        elif not session:
            words.append("--sdd-unseen")
        else:
            words = [sys.executable, "-m", "sdd", "test", "--", *words]
        environment = {k: v for k, v in os.environ.items() if not k.startswith("SDD_")}
        return Result(
            subprocess.run(
                words, cwd=tmp_path, env=environment, capture_output=True, text=True, timeout=120
            )
        )

    return run


def server(act: str = "pass", late: str = "pass") -> str:
    def block(code: str) -> str:
        return textwrap.indent(textwrap.dedent(code), "    ")

    return HTTP_TOOL.format(act=block(act), late=block(late))


# --- commands -------------------------------------------------------------------

REFUSED = "sys.exit(1) if sys.argv[1:] == ['bad'] else None\n"
BOTH = """
import pytest
@pytest.mark.spec("FR-001")
def test_it(sdd_contract):
    do_it = sdd_contract("do_it")
    do_it().expect(0)
    do_it({"what": "bad"}).expect("ERR-001")
"""


def test_a_declared_file(project):
    tool = REFUSED + "open('made.txt', 'w').write('x')"
    project(tool=tool, effects="{ files: { created: [made.txt] } }", test=BOTH).passes()


def test_an_undeclared_file(project):
    project(tool="open('made.txt', 'w')").fails("undeclared created file `made.txt`")


def test_a_file_that_is_not_written(project):
    effects = "{ files: { created: [made.txt] } }"
    project(tool=REFUSED, effects=effects, test=BOTH).fails("expected created file `made.txt`")


def test_a_failure_that_does_something(project):
    """The success is right, and the refusal leaves a file."""
    tool = "open(sys.argv[1] if sys.argv[1:] else 'made.txt', 'w').write('x')\n" + REFUSED
    project(tool=tool, effects="{ files: { created: [made.txt] } }", test=BOTH).fails(
        "a use that failed: undeclared created file `bad`"
    )


def test_a_connection_that_nobody_declared(project):
    tool = """
    try: socket.create_connection(("127.0.0.1", 9))
    except OSError: pass
    """
    project(tool=tool).fails("it connected to tcp 127.0.0.1:9, which is no service")


def test_a_name_that_is_looked_up(project):
    tool = """
    try: socket.getaddrinfo("billing.example.invalid", 443)
    except OSError: pass
    """
    project(tool=tool).fails("it asked the name server")


def test_a_file_elsewhere(project, tmp_path):
    project(tool=f"open('{tmp_path}/elsewhere', 'w')").fails(
        f"it wrote {tmp_path}/elsewhere, outside its directory"
    )


def test_a_temporary_file_that_stays(project):
    name = f"/tmp/sdd-left-{os.getpid()}"
    try:
        project(tool=f"open('{name}', 'w')").fails(f"it left the temporary file {name}")
    finally:
        Path(name).unlink(missing_ok=True)


def test_a_temporary_file_that_goes(project):
    tool = REFUSED + "import tempfile; tempfile.TemporaryFile(); f = tempfile.mkstemp()[1]\n"
    project(tool=tool + "os.unlink(f)", test=BOTH).passes()


def test_a_program_that_stays(project):
    tool = "subprocess.Popen(['sleep', '60'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)"
    test = BOTH.replace('"do_it")', '"do_it", timeout=2)')
    project(tool=tool, test=test).fails("left this running: `sleep 60`")


# --- services -------------------------------------------------------------------


def test_a_declared_call(project):
    project(tool=REFUSED + CALL, effects=CHARGE, wiring=BILLING, test=BOTH).passes()


def test_an_undeclared_call(project):
    tool = f"try: {CALL}\nexcept Exception: pass"
    project(tool=tool, wiring=BILLING).fails("undeclared external call `billing.charge`")


def test_a_call_that_is_not_made(project):
    project(tool=REFUSED, effects=CHARGE, wiring=BILLING).fails(
        "expected external call `billing.charge`, not made"
    )


def test_wrong_wiring_is_loud(project):
    """The program uses a fixed address, so the fake gets nothing."""
    tool = "\ntry: urllib.request.urlopen('http://127.0.0.1:9/charges/7')\nexcept OSError: pass"
    project(tool=tool, wiring=BILLING).fails("it connected to tcp 127.0.0.1:9")


def test_a_request_that_is_no_operation(project):
    tool = "\ntry: urllib.request.urlopen(os.environ['BILLING_URL'] + '/x')\nexcept OSError: pass"
    project(tool=tool, wiring=BILLING).fails("`billing` got GET /x, which is no operation")


def test_an_answer_that_the_test_chooses(project):
    tool = f"\ntry: {CALL}\nexcept urllib.error.HTTPError as e: sys.exit(e.code == 402)"
    test = """
    import pytest
    @pytest.mark.spec("FR-001")
    def test_it(sdd_contract, sdd_service):
        sdd_contract("do_it")().expect(0)
        sdd_service("billing").answer("charge", {"status": 402})
        sdd_contract("do_it")().expect("ERR-001")
    @pytest.mark.spec("FR-001")
    def test_the_next_test_has_the_first_answer(sdd_contract, sdd_service):
        sdd_contract("do_it")().expect(0)
    """
    project(tool=tool, effects=CHARGE, wiring=BILLING, test=test).fails(
        "a use that failed: undeclared external call `billing.charge`", "1 failed, 1 passed"
    )


def test_a_service_that_does_not_answer(project):
    tool = f"\ntry: {CALL}\nexcept OSError as e: sys.exit('Remote end closed' in str(e))"
    test = """
    import pytest
    @pytest.mark.spec("FR-001")
    def test_it(sdd_contract, sdd_service):
        sdd_service("billing").answer("charge", {"disconnect": True})
        sdd_contract("do_it")().expect("ERR-001")
    """
    project(tool=tool, effects=CHARGE, wiring=BILLING, test=test).passes()


def test_an_answer_chosen_before_anything_tells_that_a_function_comes(project):
    tool = f"def do_it(): return {CALL}.status"
    test = """
    import pytest
    @pytest.mark.parametrize("status", [202, None, 203])
    def test_not_marked(sdd_contract, sdd_service, status):
        if status:
            sdd_service("billing").answer("charge", {"status": status})
        assert sdd_contract("do_it")({}) == (status or 201)
    @pytest.mark.spec("FR-001")
    def test_it(sdd_contract):
        assert sdd_contract("do_it")({}) == 201
    """
    project(FUNCTION, CHARGE, tool, test, BILLING).passes()


def test_a_program_of_the_project_gives_the_answers(project, tmp_path):
    (tmp_path / "billing.py").write_text(
        "import http.server, sys\n"
        "charges = []\n"
        "class Handler(http.server.BaseHTTPRequestHandler):\n"
        "    def do_POST(self):\n"
        "        charges.append(self.rfile.read(int(self.headers['Content-Length'])))\n"
        "        self.send_response(200 + len(charges))\n"
        "        self.send_header('Content-Length', '0')\n"
        "        self.end_headers()\n"
        "http.server.HTTPServer(('127.0.0.1', int(sys.argv[1])), Handler).serve_forever()\n"
    )
    wiring = BILLING.rstrip() + f"\n    start: {sys.executable} {tmp_path}/billing.py {{port}}\n"
    tool = f"\nwith {CALL} as answer: assert answer.status == 201, answer.status"
    test = """
    import pytest
    @pytest.mark.spec("FR-001")
    @pytest.mark.parametrize("again", [1, 2])
    def test_it(sdd_contract, sdd_service, again):
        sdd_contract("do_it")().expect(0)
        assert [one["operation"] for one in sdd_service("billing").received()] == ["charge"]
    """
    project(tool=tool, effects=CHARGE, wiring=wiring, test=test).passes()
    project(tool=tool, wiring=wiring, test=test).fails("undeclared external call `billing.charge`")


TOOLBOX = "services: { box: { program: box, operations: [create, image rm] } }"


@pytest.fixture
def box(tmp_path, monkeypatch):
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "box").write_text("#!/bin/sh\ntouch /tmp/sdd-box-$$; rm /tmp/sdd-box-$$\n")
    (tmp_path / "bin" / "box").chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}/bin:{os.environ['PATH']}")


def test_a_program_that_is_a_service(project, box):
    tool = REFUSED + "subprocess.run(['box', '-q', 'image', 'rm', 'x'])"
    effects = "{ external_calls: [{ service: box, operation: image rm }] }"
    project(tool=tool, effects=effects, wiring=TOOLBOX, test=BOTH).passes()


def test_a_program_that_is_a_service_is_not_declared(project, box):
    tool = "subprocess.run(['sh', '-c', 'box create x'])"
    project(tool=tool, wiring=TOOLBOX).fails("undeclared external call `box.create`")


def test_a_program_without_this_operation(project, box):
    project(tool="subprocess.run(['box', 'ls'])", wiring=TOOLBOX).fails(
        "it ran `box ls`, which is no operation of `box`"
    )


# --- real services --------------------------------------------------------------

DATABASE = """
import sqlite3
with sqlite3.connect("shop.db") as db:
    db.execute("CREATE TABLE IF NOT EXISTS orders (id INTEGER, item TEXT)")
    {sql}
"""
SQLITE = "services: { shop-db: { real: sqlite, path: shop.db } }"
INSERT = "db.execute(\"INSERT INTO orders VALUES (1, 'lamp')\")"


def test_a_row_in_sqlite(project):
    tool = DATABASE.format(sql=INSERT)
    project(tool=tool, effects="{ db: { orders: +1 } }", wiring=SQLITE).passes()
    project(tool=tool, wiring=SQLITE).fails("undeclared change to `orders`: +1 rows")


def test_an_updated_row_hides_behind_a_new_one(project):
    test = """
    import sqlite3, pytest
    @pytest.mark.spec("FR-001")
    def test_it(sdd_contract, tmp_path):
        with sqlite3.connect(tmp_path / "shop.db") as db:
            db.execute("CREATE TABLE orders (id INTEGER, item TEXT)")
            db.execute("INSERT INTO orders VALUES (0, 'chair')")
        sdd_contract("do_it", directory=tmp_path)().expect(0)
    """
    tool = DATABASE.format(sql=INSERT + "; db.execute(\"UPDATE orders SET item = 'x' || id\")")
    project(tool=tool, effects="{ db: { orders: +1 } }", wiring=SQLITE, test=test).fails(
        "`orders`: expected +1 rows, seen +1 rows and 1 updated"
    )


needs_postgres = pytest.mark.skipif(
    shutil.which("psql") is None, reason="PostgreSQL is not installed"
)
needs_redis = pytest.mark.skipif(
    shutil.which("redis-server") is None, reason="Redis is not installed"
)
POSTGRES = "services: { shop-db: { real: postgres, env: DATABASE_URL, schema: schema.sql } }"


@needs_postgres
def test_a_row_in_postgres(project, tmp_path):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "schema.sql").write_text(
        "CREATE TABLE orders (id serial PRIMARY KEY, item text); CREATE TABLE log (t text);"
        "INSERT INTO orders (item) VALUES ('first');"
    )
    tool = """
    subprocess.run(["psql", "-q", os.environ["DATABASE_URL"], "-c", sys.argv[1]], check=True)
    """
    test = """
    import subprocess, pytest
    @pytest.mark.spec("FR-001")
    @pytest.mark.parametrize("time", [1, 2])
    def test_it(sdd_contract, sdd_service, time):
        url = sdd_service("shop-db").address
        subprocess.run(["psql", "-q", url, "-c", "INSERT INTO log VALUES ('setup')"], check=True)
        sdd_contract("do_it")({"what": SQL}).expect(0)
        count = "SELECT count(*) FROM orders, log"
        out = subprocess.run(["psql", "-tA", url, "-c", count], capture_output=True, text=True)
        assert out.stdout == "2\\n", "each test starts with the same rows"
    """
    one = test.replace("SQL", '"INSERT INTO orders (item) VALUES (1)"')
    project(tool=tool, effects="{ db: { orders: +1 } }", wiring=POSTGRES, test=one).passes()
    two = test.replace("SQL", '"INSERT INTO orders (item) VALUES (1); DELETE FROM log"')
    two = two.replace('assert out.stdout == "2\\n"', "assert out")
    project(tool=tool, effects="{ db: { orders: +1 } }", wiring=POSTGRES, test=two).fails(
        "undeclared change to `log`: -1 rows"
    )


@needs_redis
def test_redis(project):
    wiring = "services: { redis: { real: redis, env: { HOST: '{host}', PORT: '{port}' } } }"
    tool = """
    def redis(*words):
        base = ["redis-cli", "-h", os.environ["HOST"], "-p", os.environ["PORT"]]
        subprocess.run([*base, *words], check=True, stdout=subprocess.DEVNULL)
    redis("SET", "cart:42", "a b")
    redis("DEL", "cart:41")
    redis("PUBLISH", "OrderPlaced", "{}")
    redis("GET", "other")
    """
    effects = '{ cache_set: ["cart:{id}"], cache_invalidated: ["cart:41"], events: [OrderPlaced] }'
    project(tool=tool, effects=effects, wiring=wiring).passes()
    project(tool=tool, wiring=wiring).fails(
        "undeclared event `OrderPlaced`",
        "undeclared cache write `cart:42`",
        "undeclared cache invalidation `cart:41`",
    )


def test_another_kind_of_server(project, tmp_path):
    """A toy message broker: a command of the project reads what arrived."""
    (tmp_path / "broker.py").write_text(
        "import socket, sys\n"
        "s = socket.create_server(('127.0.0.1', int(sys.argv[1]))); got = []\n"
        "while True:\n"
        "    c = s.accept()[0]; word = c.recv(99).decode()\n"
        "    if word == 'list': c.sendall(' '.join(got).encode())\n"
        "    elif word: got.append(word)\n"
        "    c.close()\n"
    )
    (tmp_path / "read.py").write_text(
        "import json, socket, sys\n"
        "c = socket.create_connection(('127.0.0.1', int(sys.argv[1]))); c.sendall(b'list')\n"
        "print(json.dumps({'events': c.recv(999).decode().split()}))\n"
    )
    wiring = """
    services:
      bus:
        real: other
        env: { BUS: "{port}" }
        start: "{python} {tmp}/broker.py {port}"
        read: "{python} {tmp}/read.py {port}"
    """
    tool = """
    c = socket.create_connection(("127.0.0.1", int(os.environ["BUS"])))
    c.sendall(b"OrderPlaced"); c.recv(1)
    """
    project(tool=tool, effects="{ events: [OrderPlaced] }", wiring=wiring).passes()
    project(tool=tool, wiring=wiring).fails("undeclared event `OrderPlaced`")


def test_mail(project):
    wiring = "services: { mail: { fake: smtp, env: { PORT: '{port}' } } }"
    tool = """
    import smtplib
    with smtplib.SMTP("127.0.0.1", int(os.environ["PORT"])) as mail:
        mail.sendmail("a@example.com", ["b@example.com"], "Subject: hi\\n\\nhi")
    """
    effects = "{ external_calls: [{ service: mail, operation: send }] }"
    project(tool=tool, effects=effects, wiring=wiring).passes()
    project(tool=tool, wiring=wiring).fails("undeclared external call `mail.send`")


def test_a_grpc_service(project, tmp_path):
    pytest.importorskip("grpc_tools")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "bill.proto").write_text(
        'syntax = "proto3"; package bill; message M { string id = 1; }'
        "service Bill { rpc Charge(M) returns (M); }"
    )
    wiring = """
    services:
      bill:
        fake: grpc
        env: BILL
        proto: bill.proto
        operations: { charge: { method: bill.Bill/Charge, answer: { response: { id: a } } } }
    """
    tool = """
    import grpc
    with grpc.insecure_channel(os.environ["BILL"]) as channel:
        assert channel.unary_unary("/bill.Bill/Charge")(b"") == b"\\n\\x01a"
    """
    effects = "{ external_calls: [{ service: bill, operation: charge }] }"
    project(tool=tool, effects=effects, wiring=wiring).passes()


def test_uses_that_start_at_the_same_moment(project):
    test = """
    import pytest
    from concurrent.futures import ThreadPoolExecutor
    @pytest.mark.spec("FR-001")
    @pytest.mark.parametrize("turn", range(5))
    def test_it(sdd_contract, turn):
        use = sdd_contract("do_it")
        with ThreadPoolExecutor(4) as pool:
            for answer in pool.map(lambda _: use(), range(4)):
                answer.expect(0)
    """
    tool = "import tempfile; open(tempfile.mktemp(dir='.', suffix='.txt'), 'w').close()"
    effects = "{ files: { created: ['*.txt'] } }"
    project(tool=tool, effects=effects, test=test).passes()


def test_a_problem_that_the_test_catches(project):
    test = """
    import pytest
    @pytest.mark.spec("FR-001")
    def test_it(sdd_contract):
        sdd_contract("do_it")().expect(0)
        with pytest.raises(AssertionError):
            sdd_contract("do_it")().expect("ERR-001")
    """
    project(test=test).fails("expected ERR-001, got outcome 0")


# --- servers --------------------------------------------------------------------


def test_a_server_that_is_right(project):
    tool = server(f"open('made.txt', 'w'); {CALL}")
    effects = CHARGE.replace("{ ext", "{ files: { created: [made.txt] }, ext", 1)
    project(SERVER, effects, tool, wiring=PROGRAM + BILLING, outcome=200).passes()


def test_a_server_that_calls_after_its_answer(project):
    tool = server(late=f"time.sleep(0.3); {CALL}")
    project(SERVER, "{}", tool, wiring=PROGRAM + BILLING, outcome=200).fails(
        "undeclared external call `billing.charge`"
    )


def test_a_server_that_writes_after_its_answer(project):
    tool = server(late="time.sleep(0.3); open('late.txt', 'w')")
    project(SERVER, "{}", tool, wiring=PROGRAM, outcome=200).fails(
        "undeclared created file `late.txt`"
    )


def test_what_the_test_does_is_not_an_effect(project):
    test = """
    import pytest
    @pytest.mark.spec("FR-001")
    def test_it(sdd_contract, tmp_path):
        do_it = sdd_contract("do_it", directory=tmp_path)
        do_it({}).expect(200)
        (tmp_path / "by_the_test.txt").write_text("x")
        do_it({}).expect(200)
        (tmp_path / "also.txt").write_text("x")
    """
    project(SERVER, "{}", server(), test, PROGRAM).passes()


def test_a_server_that_does_not_start(project):
    project(SERVER, "{}", "sys.exit('no port')", wiring=PROGRAM, outcome=200).fails(
        "`server` ended when it started:", "no port"
    )


def test_a_server_that_nobody_described(project):
    project(SERVER, "{}", server(), outcome=200).fails("describe it in the programs of")


# --- functions ------------------------------------------------------------------

CALL_IT = """
import pytest, time
@pytest.mark.spec("FR-001")
def test_it(sdd_contract, tmp_path):
    (tmp_path / "before").write_text("x")
    sdd_contract("do_it", directory=tmp_path)({}, **CONTEXT)
    (tmp_path / "after").write_text("x")
    time.sleep(WAIT)
"""


def called(context: str = "{'root': tmp_path}", wait: float = 0) -> str:
    return CALL_IT.replace("CONTEXT", context).replace("WAIT", str(wait))


def test_a_function_that_is_right(project):
    tool = "def do_it(root): (root / 'made').write_text('x'); " + CALL
    effects = CHARGE.replace("{ ext", "{ files: { created: [made] }, ext", 1)
    project(FUNCTION, effects, tool, called(), BILLING).passes()


@pytest.mark.parametrize(
    ("code", "told"),
    [
        ("(root / 'made').write_text('x')", "undeclared created file `made`"),
        ("(root / 'before').unlink()", "undeclared deleted file `before`"),
        ("subprocess.run(['touch', root / 'child'])", "undeclared created file `child`"),
        ("socket.socket().connect_ex(('127.0.0.1', 9))", "it connected to tcp 127.0.0.1:9"),
        (
            "threading.Thread(target=lambda: (time.sleep(.2), (root / 'l').touch())).start()",
            "undeclared created file `l`",
        ),
        (f"threading.Thread(target=lambda: (time.sleep(.2), {CALL})).start()", "`billing.charge`"),
    ],
)
def test_a_function_that_is_wrong(project, code, told):
    tool = f"def do_it(root): {code}"
    project(FUNCTION, "{}", tool, called(wait=0.6), BILLING).fails(told)


def test_tests_in_other_processes_are_seen_apart(project):
    pytest.importorskip("xdist")
    test = """
    import pytest, subprocess
    @pytest.mark.spec("FR-001")
    @pytest.mark.parametrize("number", range(8))
    def test_it(sdd_contract, tmp_path, number):
        loop = "i=0; while [ $i -lt 20 ]; do i=$((i+1)); touch other-$i; done"
        subprocess.run(["sh", "-c", loop], cwd=tmp_path)
        for _ in range(10):
            sdd_contract("do_it")({})
    """
    tool = "def do_it(): time.sleep(.01)"
    project(FUNCTION, "{}", tool, test, options=("-n", "4")).passes()


def test_a_connection_that_was_open_before(project):
    test = """
    import socket, pytest
    @pytest.mark.spec("FR-001")
    def test_it(sdd_contract):
        with socket.create_server(("127.0.0.1", 0)) as server:
            pool = socket.create_connection(server.getsockname())
            sdd_contract("do_it")({}, pool=pool)
    """
    project(FUNCTION, "{}", "def do_it(pool): pool.sendall(b'x')", test).fails(
        "it can use a connection to tcp 127.0.0.1"
    )


def test_a_server_inside_the_test(project):
    """The test made its own fake and forgot to say what it got."""
    test = """
    import socket, pytest
    @pytest.mark.spec("FR-001")
    def test_it(sdd_contract):
        with socket.create_server(("127.0.0.1", 0)) as server:
            sdd_contract("do_it")({}, address=server.getsockname())
    """
    tool = "def do_it(address): socket.create_connection(address).sendall(b'x')"
    project(FUNCTION, "{}", tool, test).fails("which is no service in wiring.yaml")


# --- the rules of a test --------------------------------------------------------


def test_an_answer_that_nobody_checked(project):
    test = """
    import pytest
    @pytest.mark.spec("FR-001")
    def test_it(sdd_contract):
        sdd_contract("do_it")()
    """
    project(test=test).fails("`do_it` was used, but its outcome was never checked")


def test_without_a_session_nothing_is_proven(project):
    project(session=False).tells("unproven", "the tests ran with --sdd-unseen", "1 passed")


def test_plain_pytest_is_observed(project):
    """`pytest` alone does what `sdd test` does."""
    project(session="pytest").passes()
    lies = project(session="pytest", tool="open('made.txt', 'w')")
    lies.fails("undeclared created file `made.txt`")
    assert lies.text.count("1 failed") == 1, lies.text


@pytest.mark.parametrize("when", ["before", "during"])
def test_the_connection_to_the_test_runner(tmp_path, project, when):
    """`dotnet test` listens, and the process of the tests connects to it at its start."""
    connect = "kept.append(socket.create_connection(('127.0.0.1', int(os.environ['RUNNER']))))"
    tool = f"kept = []\n{connect if when == 'before' else ''}\ndef do_it():\n    "
    tool += connect if when == "during" else "pass"
    test = """
    import pytest
    from code_under_test import do_it
    @pytest.mark.spec("FR-001")
    def test_it(sdd_contract):
        sdd_contract("do_it")({})
    """
    project(contract=FUNCTION, tool=tool, test=test, options=["--collect-only"])
    server = socket.create_server(("127.0.0.1", 0))
    words = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"]
    environment = {k: v for k, v in os.environ.items() if not k.startswith("SDD_")}
    environment["RUNNER"] = str(server.getsockname()[1])
    done = subprocess.run(words, cwd=tmp_path, env=environment, capture_output=True, text=True)
    assert (done.returncode == 0) == (when == "before"), done.stdout + done.stderr
    assert ("it connected to tcp" in done.stdout) == (when == "during"), done.stdout


@pytest.mark.parametrize("hangs", [False, True])
def test_say_that_strace_failed(tmp_path, project, hangs):
    """It ends, or it hangs, while the tests run: nothing stays behind, and sdd does not wait."""
    test = """
    import os, pathlib, subprocess, time
    def test_it():
        sleeper = subprocess.Popen(["sleep", "300"])
        pathlib.Path("part").write_text(f"{os.getppid()} {os.getpid()} {sleeper.pid}")
        pathlib.Path("part").rename("numbers")
        time.sleep(300)
    """
    project(test=test, options=["--collect-only"])
    words = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"]
    environment = {k: v for k, v in os.environ.items() if not k.startswith("SDD_")}
    if hangs:  # a strace that does not end when it failed
        shim = tmp_path / "bin" / "strace"
        shim.parent.mkdir()
        real = shutil.which("strace")
        shim.write_text(
            f'#!/bin/sh\n{real} "$@"\ncode=$?\n[ $code = 137 ] && exec sleep 99\nexit $code\n'
        )
        shim.chmod(0o755)
        environment["PATH"] = f"{shim.parent}:{environment['PATH']}"
    run = subprocess.Popen(words, cwd=tmp_path, env=environment, stderr=subprocess.PIPE, text=True)
    numbers = tmp_path / "numbers"
    wait_until(numbers.exists)
    strace, tests, sleeper = map(int, numbers.read_text().split())

    os.kill(strace, signal.SIGKILL)
    if hangs:
        os.kill(tests, signal.SIGKILL)
    _, told = run.communicate(timeout=60)

    assert run.returncode == 1
    assert "strace failed, so the tests did not run to their end" in told
    wait_until(lambda: ended(tests) and ended(sleeper))


def wait_until(ready):
    deadline = time.monotonic() + 30
    while not ready():
        assert time.monotonic() < deadline, "it did not happen"
        time.sleep(0.05)


def ended(number):
    try:
        return Path(f"/proc/{number}/stat").read_text().rpartition(")")[2].split()[0] in "ZX"
    except OSError:
        return True


@pytest.mark.parametrize("place", ["results.txt", "project/results.txt"])
@pytest.mark.parametrize("session", ["pytest", True])
@pytest.mark.parametrize("options", [[], ["-n", "2"]])
def test_the_output_of_the_tests_goes_to_a_file(tmp_path, project, place, session, options):
    """`pytest > results.txt`, outside and inside the directory that the function can change."""
    where = tmp_path / "project"
    where.mkdir()
    test = """
    import pathlib, pytest
    from code_under_test import do_it
    @pytest.mark.spec("FR-001")
    @pytest.mark.parametrize("number", range(6))
    def test_it(sdd_contract, number, capfd):
        with capfd.disabled():
            sdd_contract("do_it", directory="project")({})
    """
    words = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *options]
    if session is True:
        words = [sys.executable, "-m", "sdd", "test", "--", *words]
    environment = {k: v for k, v in os.environ.items() if not k.startswith("SDD_")}
    for act, code in (
        ("print('x' * 9000, flush=True)", 0),
        (f"open({place!r}, 'a').write('x')", 1),
    ):
        project(FUNCTION, "{}", f"def do_it(_=None): {act}", test, options=["--collect-only"])
        with open(tmp_path / place, "w") as out:
            done = subprocess.run(
                words, cwd=tmp_path, env=environment, stdout=out, stderr=out, timeout=120
            )
        text = (tmp_path / place).read_text()
        assert done.returncode == code, text
        assert ("results.txt" in text) == bool(code), text


def test_plain_pytest_in_processes(project):
    tool = "open('made.txt', 'w')"
    project(session="pytest", tool=tool, options=["-n", "2"]).fails("undeclared created file")


def test_plain_pytest_without_strace(project, monkeypatch):
    monkeypatch.setenv("PATH", "/nowhere")
    project(session="pytest").tells("strace is not installed", "unproven", "1 passed")


def test_plain_pytest_that_only_shows(project):
    result = project(session="pytest", tool="open('made.txt', 'w')", options=["--collect-only"])
    assert result.code == 0 and "test_it" in result.text, result.text


def test_a_test_that_shows_only_a_failure(project):
    effects = "{ files: { created: [made.txt] } }"
    project(tool=REFUSED, effects=effects, given='{"what": "bad"}', outcome="ERR-001").tells(
        "unproven", "its tests show only failures", "1 passed"
    )


def test_a_refused_call_with_side_effects(project, tmp_path):
    tool = server("open('log.txt', 'w'); return 409")
    test = """
    import pytest
    from sdd.testing import authorization, contract
    @authorization("do_it")
    def as_role(role):
        return contract("do_it")({})
    """
    project(SERVER, "{}", tool, test, PROGRAM)
    (tmp_path / "tests" / "test_demo.py").rename(tmp_path / "tests" / "conftest.py")
    path = tmp_path / "spec" / "demo.spec.yaml"
    path.write_text(
        path.read_text() + "security:\n  authz: { guest: [] }\n  denied_error: ERR-001\n"
    )
    done = subprocess.run(
        [sys.executable, "-m", "sdd", "test", "--", sys.executable, "-m", "pytest", "-q"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert "the refused call had side effects" in done.stdout, done.stdout


def test_the_result_is_that_of_the_tests():
    for code in (0, 3):
        words = [sys.executable, "-m", "sdd", "test", "--", "sh", "-c", f"exit {code}"]
        assert subprocess.run(words).returncode == code


# --- in parallel ----------------------------------------------------------------

PARALLEL = """
import time, pytest
@pytest.mark.spec("FR-001")
@pytest.mark.parametrize("number", range(6))
def test_calls(sdd_contract, number):
    sdd_contract("do_it")(GIVEN)EXPECT

@pytest.mark.spec("FR-001")
@pytest.mark.parametrize("number", range(6))
def test_also_calls(sdd_contract, number):
    sdd_contract("do_it")(GIVEN)EXPECT
"""


@pytest.mark.parametrize("kind", ["server", "command", "function"])
def test_tests_that_run_at_the_same_time(project, kind):
    """Each does one call in the middle of a second. A mistake would count two, or none."""
    pytest.importorskip("xdist")
    slow = f"time.sleep(0.5); {CALL}; time.sleep(0.5)"
    contract, tool, wiring, expect = {
        "server": (SERVER, server(slow), PROGRAM + BILLING, ".expect(200)"),
        "command": (COMMAND, slow, BILLING, ".expect(0)"),
        "function": (FUNCTION, f"def do_it(): {slow}", BILLING, ""),
    }[kind]
    test = PARALLEL.replace("GIVEN", "{}").replace("EXPECT", expect)
    result = project(contract, CHARGE, tool, test, wiring, options=("-n", "6", "--durations=0"))
    assert result.code == 0 and "unproven" not in result.text, result.text
    seconds = float(result.text.split(" passed in ")[1].split("s")[0])
    assert seconds < 12, "they ran one after the other"
