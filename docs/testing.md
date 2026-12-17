# Testing

Each language has an sdd runtime. All runtimes have the same features and messages. The examples below are for Python. The `sdd guide` command shows the API for the language of your project.

Run the tests in the devcontainer, with the usual command of your language and all its options:

```bash
pytest -k total
go test ./...
cargo test
mvn test
```

The tests start again in a process that sdd looks at. `sdd test` runs the test command of the language, and `sdd test -- <command>` runs any other command. The result is the same.

| Language | What starts the tests again |
|---|---|
| Python | The pytest plugin |
| JavaScript, TypeScript, Go, Rust, Ruby, PHP, C, C++ | The sdd runtime, when the tests load it |
| Java, Kotlin | `<jvm>` in `pom.xml`, for `mvn test` |
| C# | `Sdd.targets` in the project of the tests, for `dotnet test` |

In Java, Kotlin and C#, an IDE that does not use `mvn test` or `dotnet test` does not look at the side effects. Run `sdd test` there.

To use the real services and not those of `wiring.yaml`, set `SDD_UNSEEN` to a reason: `SDD_UNSEEN="real services" go test ./...`. In Python, you can also use `pytest --sdd-unseen`. Then nothing looks at the side effects, and the requirements that have side effects are `unproven`.

## Generated tests

sdd makes these tests from the spec:

| Test | Checks | You must give |
|---|---|---|
| `<contract>[schema]` | The input and output schemas of a function are valid. | Nothing |
| `<rule>[<row>]` | One row of a decision table. | A rule binding |
| `<state machine>[<state>]` | Allowed transitions succeed. Other transitions fail and do not change the state. | A state machine binding |
| `<contract>[performance]` | p50, p95 and p99 latency are in the budget. | A performance binding |
| `<contract>[as-<role>]` | One cell of the authorization matrix. | An authorization binding |

A binding connects a generated test to your code. When a binding is missing, the test is skipped and the item is not covered. See [`examples/orders/tests/bindings.py`](../examples/orders/tests/bindings.py).

## Your tests

Link each test to a requirement ID:

```python
@pytest.mark.spec("FR-001")
def test_place_order(sdd_contract):
    place_order = sdd_contract("place_order")

    answer = place_order({"body": {"item": "lamp", "quantity": 1}}).expect(201)

    assert answer.body["status"] == "pending"


@pytest.mark.spec("FR-002")
def test_refuse_an_item_that_is_sold_out(sdd_contract):
    sdd_contract("place_order")({"body": {"item": "chair", "quantity": 1}}).expect("ERR-002")
```

`place_order` is the name of a contract in the spec. The test sends the input first. Then `expect` checks the answer: an outcome (`201`), or an error of the catalog (`"ERR-002"`). The test says nothing about side effects. sdd sees them.

sdd uses the real interface: it runs the installed program, or it starts your server and sends the request. It compares each answer with the contract.

| `kind` | Input | Options | Answer |
|---|---|---|---|
| `cli` | arguments and options by name, `environment`, and `stdin` (piped) or `typed` (a person types it in a terminal) | `directory`, `environment`, `timeout` | `exit_code`, `stdout`, `stderr` |
| `http` | `path`, `query`, `headers`, `body` | `directory`, `base_url`, `timeout` | `status`, `headers`, `body` |
| `graphql` | `variables`, `headers` | `directory`, `base_url`, `timeout` | `data`, `errors` |
| `grpc` | `request`, `metadata` | `directory`, `base_url`, `timeout` | `status`, `message`, `response`, `metadata` |
| `event`, published | `payload`, `headers`: the message that your test got | | |
| `event`, consumed | `payload`, `headers` | your function, which gets the message | `code` |
| `file`, written | `parameters` | `directory` | `path`, `content` |
| `file`, read | `parameters`, `content` | `directory`, and your function, which gets the path | `code` |
| `function` | the input of the function | your function, and `directory` | the result of your function |

- Each answer also has `outcome` and `error`. A function has no `expect`: use its result, or `with place_order.raises("ERR-001"):`.
- `directory` is the directory in which the program works. The default is a new directory for each test.
- For a file, `directory` replaces the project directory, `~` and `/` in the path of the file.
- `base_url` is for a server that sdd does not start. sdd cannot see its side effects, and the requirement is `unproven`.
- `timeout` is in seconds. The default is 60.
- In a binding, use `sdd.testing.contract("name", ...)`.
- If a test of a requirement does not check an answer with `expect`, the test fails.

[`examples/shop`](../examples/shop/tests/test_shop.py) has a test for each kind. [`examples/orders`](../examples/orders/tests/test_order_placement.py) has tests of functions. For the API of your language, refer to `sdd guide`.

## Side effects

A side effect is all that leaves the program: a file, a connection, a message, or a program that it starts. A change in the memory of the program is not a side effect.

sdd looks at the tests, and at all the programs that they start, from outside. It uses `strace`, which gets each system call from Linux. Then it compares what occurred with the `side_effects` of the requirement:

- If a declared side effect does not occur, the test fails.
- If a side effect occurs that the requirement does not declare, the test fails.
- If sdd cannot tell what occurred, for example a connection to an unknown address, the test fails.
- If nothing looked, for example because `strace` is not installed, the status of the requirement is `unproven`.

A test cannot add, remove or accept a side effect. These rules tell what counts:

- Only the uses of the contract of the requirement count. Uses of other contracts are setup, but an unknown connection or file fails the test there also.
- What the test does between two uses does not count.
- A use that fails must do nothing. If a failure does something, write a requirement for it.

### Connect the services

sdd must know what is behind each connection. Write this one time for the project, in `tests/wiring.yaml`:

```yaml
programs:
  web:
    start: python -m shop.web {port}
    contracts: [place_order, cancel_order]
services:
  billing:
    fake: http
    env: BILLING_URL
    operations:
      charge: { request: "POST /charges", answer: { status: 201 } }
  shop-db:
    real: sqlite
    path: shop.db
  redis:
    real: redis
    env: REDIS_URL
```

A program is a server. sdd starts it with the command in `start`, when a test uses one of its `contracts`. `{port}` is a free port, and `{directory}` is the directory of the test.

A service is all that a program uses outside itself. The program gets its address from the variable in `env`.

| Service | What sdd does | What the spec declares |
|---|---|---|
| `fake: http`, `grpc` or `smtp` | It answers in place of the service, and records the requests. With `start` (only `http`), a program of your project gives the answers that the test does not choose, and sdd records the requests. | `external_calls` |
| `real: postgres` or `sqlite` | It compares all the tables before and after. `schema` is a file with SQL. | `db` |
| `real: redis` | It records the commands. | `events` (PUBLISH, XADD), `cache_set`, `cache_invalidated` |
| `real: other` | It starts the server with `start`. It gets the contents from the program in `read`, as JSON: `db`, `events`, `cache`. | `db`, `events`, `cache_set`, `cache_invalidated` |
| `program: docker` | It records each command. Use it for a program whose work occurs outside it. | `external_calls` |

Files need no service: sdd compares the directory of the test, and the `HOME` that the test gives.

A test can change the answer of a fake, and can read what arrived:

```python
billing = sdd_service("billing")
billing.answer("charge", {"status": 402})
...
assert billing.received()[0]["body"]["amount"] == 500
```

For a service that does not answer, use `billing.answer("charge", {"disconnect": True})`. With gRPC, use the status `UNAVAILABLE`.

`sdd_service("shop-db").address` is the address for the test itself.

The wiring cannot accept a side effect. Only the spec can do that.

### Tests that run in parallel

Tests can run in parallel. Each test gets its own directory, its own servers on free ports, and its own services: for PostgreSQL a new database, for Redis a new server. Thus, a side effect is always found in the test that made it.

One case uses turns: tests of functions in one process. A test that calls functions runs alone in its process, because nobody can tell from outside which of two tests made a file. Tests in different processes do not wait. The uses that one test sends at the same moment also run one after the other.

### Limits

- sdd can look at side effects only on Linux. On macOS and Windows, use the devcontainer. The image must have the same processor type as the computer, because `strace` does not operate in an emulator.
- sdd does not see changes in memory.
- sdd sees only the code that a test runs.
- For `program: docker`, sdd sees the command, not what docker does with it.
- `io_uring` is blocked during the tests. Programs then use other system calls.
- `sudo` does not operate in a program that sdd runs.

## Coverage and strict mode

After each run, sdd shows the coverage:

```
order-placement: 12/12 spec items covered
```

- A requirement is covered when a test of it passes and uses its contract through sdd. If no passing test uses the contract, or if its side effects are not proven, the status is `unproven`.
- An outcome of an interface is covered when a passing test sees it.

In strict mode, the run fails when an item has no passing test. New projects use strict mode. sdd does not apply strict mode when you run only some of the tests.
