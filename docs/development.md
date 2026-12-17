# Development of sdd

You need only Docker. Do not install tools on your computer.

## Environment

Open this repository in VS Code. Select **Reopen in Container**. The container has Python and the toolchain of each language.

To change the container after you change a language, run:

```bash
python -m sdd.languages > .devcontainer/Dockerfile
```

## Tests

```bash
pytest                              # sdd and all languages
scripts/check-language.sh rust      # one language, in Docker
```

## sdd from this repository

`scripts/sdd` runs the sdd command from the sources in this repository. It builds the image again when the sources change.

```bash
alias sdd="$PWD/scripts/sdd"
scripts/new-project.sh ~/dev/my-service --language rust   # make a project in a different directory
```

## The session protocol

When `SDD_SESSION` and `SDD_UNSEEN` are not set, a runtime first starts its tests again with `sdd test -- <its own command>`, before it loads the code of the project. `sdd test -- <command>` runs the test command under `strace`, and sets `SDD_SESSION` to a directory. The runtimes tell it what the running test does. Each runtime has its own client, because a function must run in the test process itself.

`$SDD_SESSION` holds the directories `0`, `1`, `2`... One request:

1. Take a free place: create `<n>/claimed` with the "fail if it exists" flag (`O_CREAT | O_EXCL`). Try each place, then wait 10 ms and try again, up to 10 minutes.
2. Open `<n>/ask` for writing (a FIFO), write one JSON object and a newline, and close it. Open it again for each request: that shows sdd in which process and at which moment the request was made.
3. Open `<n>/answer` (a FIFO), and read one line: a JSON object. Never wait for the end of the file.
4. Delete `<n>/claimed`, also after a failure.

If `ok` is false, the test fails with the message `problem`. Each request has:

| Field | Value |
|---|---|
| `do` | the step |
| `test` | the unique name of the test |
| `specs` | the absolute paths of the spec files or directories |
| `requirements` | the requirements that the test shows, as `feature:FR-001` |

| `do` | Other fields | Result |
|---|---|---|
| `begin` | `contract`, `options` (only `directory`), `environ` | A function of the project starts. The runtime calls it immediately after the answer. |
| `end` | `contract`, `failed` | It returned, or it failed. Send it also after an exception. |
| `exchange` | `contract`, `options`, `input`, `environ` | `outcome`, `error` (null if none), `observation`: sdd used the interface |
| `prepare` | `contract`, `options`, `input`, `environ` | `given` (`path`, `payload`, `headers`), `refused`: for what the feature reads (mode `deliver`). Call the function of the test immediately. |
| `judge` | `contract`, `refused`, and `error` (a code) and `message` if the function failed | `outcome`, `error`, `observation` |
| `service` | `service`; also `operation` and `answers` (a list), or `received: true` | `address`, or `received`; nothing more after `operation` |
| `finish` | `denied`: true if the test is of a role that was refused | `problems`, `proven`, `unproven` |

`contract` is `<feature>:<name>`. `options` can have `base_url`, `directory` (absolute), `environment` (null removes a variable) and `timeout`. `environ` is the environment of the test process.

Rules for a runtime:

- Send `finish` once for each test that sent a request, also when the test failed (then ignore the result). If the test passed, each text in `problems` makes it fail.
- `proven` is a list of requirements, and `unproven` gives the reason for others. A requirement that declares `side_effects` is covered only if a passing test has it in `proven`. Otherwise its status is `unproven`: `its side effects are not proven: <reason>`.
- A test of a requirement fails if it did not check an answer with `expect`.
- A problem of `sdd` or of an interface fails the test, also if the test ignores it.
- No part of a runtime can add, remove or accept a side effect.
- Nothing is global: two tests can run at the same time in different threads. But a test that calls functions must run alone in its process, its setup included: what another test does there at that moment looks as if the function did it. If the test runner can use threads, hold a lock for the whole test.

Without `SDD_SESSION`, do not use the protocol. `begin`, `end` and `finish` do nothing, `service` is an error, and each requirement that declares `side_effects` is `unproven`. The reason is the value of `SDD_UNSEEN`, or ``run the tests with `sdd test`: nobody saw what this test did``. For `exchange`, `prepare` and `judge`, run `sdd exchange <specs>` and give it the same object with `step` in place of `do` on its standard input.

## Publish the image

1. Set the version in `pyproject.toml` and in `install.sh` (`SDD_VERSION`).
2. Push a tag with the same version, for example `v0.2.0`.

The `publish` workflow builds the image and pushes it to `ghcr.io/jfgauron/sdd`. It stops if the versions are not the same.

## Layout

| Path | Contents |
|---|---|
| `src/sdd/` | The sdd command and the Python runtime |
| `src/sdd/runtimes/` | The runtimes for the other languages |
| `src/sdd/templates/languages/` | The project templates of each language |
| `examples/orders/` | A complete Python project |
| `examples/shop/` | A Python project with each kind of interface |
| `schema/` | The JSON Schema of the spec format |
| `scripts/` | Docker scripts |
| `tests/` | The tests of sdd |
