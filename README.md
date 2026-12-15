# sdd: spec-driven development for 12 languages

A YAML spec is the **source of truth** for a feature. From it, `sdd`:

1. **validates** the spec: strict schema, plus cross-reference checks (every error, contract and state a spec mentions must be defined);
2. **renders** human-readable Markdown: requirements, contract tables, decision tables, Mermaid state diagrams, error catalog, authorization matrix and performance budgets;
3. **drives tests**: generates tests from decision tables, state machines, the authorization matrix and performance budgets, checks side effects and contracts in hand-written tests, and fails the build when a spec item has no passing test. Python projects use a pytest plugin; Rust projects use a crate that plugs into `cargo test`.

### Languages

The `sdd` CLI (Python) is the core for every language: it parses specs, resolves `$ref`s, validates them, renders docs and slices context. Language runtimes do not re-implement any of that. They read `sdd export`, which prints the validated specs as one JSON document (versioned with `sdd_ir`), and run the tests natively:

`sdd init --language <name>` creates a project for any of these. They are listed in order of popularity (Stack Overflow developer survey, general-purpose languages):

| `--language` | Runtime (`src/sdd/runtimes/`) | Tests run with |
| --- | --- | --- |
| `javascript` | `javascript` (node:test, Ajv) | `npm test` |
| `python` | `sdd.pytest_plugin` (in the package) | `pytest` |
| `typescript` | `javascript` (same runtime, typed; Node runs `.ts` directly) | `npm test`, `tsc --noEmit` |
| `java` | `jvm` (JUnit dynamic tests) | `mvn -B -ntp test` |
| `csharp` | `dotnet` (NUnit) | `dotnet test` |
| `cpp` | `cpp` (GoogleTest) | CMake + the test binary |
| `c` | `cpp` (C code, tested from C++ with GoogleTest) | CMake + the test binary |
| `php` | `php` (PHPUnit) | `vendor/bin/phpunit` |
| `go` | `go` (`testing` subtests) | `go test -v ./...` |
| `rust` | `rust` (libtest-mimic) | `cargo test` |
| `kotlin` | `jvm` (same runtime as Java) | `mvn -B -ntp test` |
| `ruby` | `ruby` (RSpec) | `bundle exec rspec` |

Every runtime has the same features and messages: tests generated from decision tables, state machines, performance budgets and the authorization matrix; requirement tests linked to IDs; the side-effects recorder; the contract guard; the coverage report and strict mode.

Each language is one folder, `src/sdd/templates/languages/<name>/`: `language.toml` (files, commands, toolchain, detection; format in `src/sdd/languages.py`), the project templates, the `sdd guide` section for its tests, and `install-toolchain.sh` for its devcontainer image. To add a language, add a folder and (unless it can reuse one) a runtime, then run `scripts/check-language.sh <name>`. The same acceptance tests (`tests/test_languages.py`) apply to every language: the runtime's own tests pass; a generated project passes its strict suite and lint; a copy whose code no longer matches the spec fails.

## Getting started

Open the folder in VS Code and choose **Reopen in Container**. The devcontainer (Python plus every language's toolchain; `.devcontainer/Dockerfile` is generated with `python -m sdd.languages > .devcontainer/Dockerfile`) installs the package, generates the JSON Schema and renders the example. Nothing is installed on your machine.

```bash
sdd init my-service [--language rust]                        # new project (see below)
sdd new order-placement -d spec                              # skeleton spec that already validates
sdd validate examples/orders/spec                            # check specs
sdd context examples/orders/spec/order_placement.spec.yaml FR-003   # minimal slice for one task
sdd guide                                                    # authoring rules + example (paste into an LLM prompt)
sdd export   examples/orders/spec                            # validated specs as JSON (read by language runtimes)
sdd render   examples/orders/spec -o examples/orders/docs    # write Markdown
sdd render   examples/orders/spec -o examples/orders/docs --check   # CI: fail if docs are stale
sdd schema   -o schema/spec.schema.json                      # regenerate editor schema
pytest
```

Inside the container, files named `*.spec.yaml` get autocomplete and inline validation from `schema/spec.schema.json`.

## Install the `sdd` command

With only Docker installed, on any machine:

```bash
curl -fsSL https://raw.githubusercontent.com/OWNER/sdd/main/install.sh | bash
```

This pulls the published image (Python and sdd, no language toolchains) and writes a small `sdd` wrapper to `~/.local/bin` (`SDD_INSTALL_DIR` to change it; `SDD_VERSION` or `SDD_IMAGE` to pick the image). Then, from any folder:

```bash
sdd init billing-service --language go       # new project in ./billing-service
cd billing-service
sdd new order-placement                      # then validate, render, context, export, guide, vendor, schema
sdd validate spec
```

The wrapper runs the image on the current directory, as you, so the files it writes are yours. Only the current directory is mounted, at the same path, so paths given to `sdd` must be inside it. Running a project's tests needs its language toolchain: use the project's own devcontainer, which has it, and sdd too.

### Publishing the image

```bash
docker login ghcr.io
docker buildx build --platform linux/amd64,linux/arm64 \
  -t ghcr.io/OWNER/sdd:0.1.0 -t ghcr.io/OWNER/sdd:latest --push .
```

Tag with the version in `pyproject.toml`, and set the same version as `SDD_VERSION`'s default in `install.sh`.

### Working on sdd itself

`scripts/sdd` is the same wrapper, but it builds the image from this repository's sources, and rebuilds it whenever they change (it carries a hash of them): `alias sdd="$PWD/scripts/sdd"`.

## Start a new project

From this repository, with only Docker installed:

```bash
scripts/sdd init my-service                                 # in the current directory (see above)
scripts/new-project.sh ~/dev/my-service                     # anywhere; Python; options: --name my-service --force
scripts/new-project.sh ~/dev/my-service --language rust     # or any language in the table above
scripts/check-language.sh rust                              # check a language end to end (Docker only)
```

Or, inside this repo's devcontainer (the project is created inside the mounted folder): `sdd init <dir>`.

This generates a self-contained project whose tests pass from the first run. sdd is copied into it (`vendor/sdd/`), so it does not depend on this repository:

```
my-service/
  .devcontainer/devcontainer.json   installs sdd from vendor/sdd, editor schema for *.spec.yaml
  vendor/sdd/                       the vendored copy of sdd (an installable package)
  pyproject.toml                    pytest configured with sdd_specs = ["spec"], sdd_strict = true
  AGENTS.md                         workflow rules for coding agents
  spec/greeting.spec.yaml           small example feature: requirement, contract, rule, error, side effects
  src/my_service/greeting.py        its implementation
  tests/conftest.py, test_greeting.py   its bindings and requirement tests
```

Open it in VS Code, choose **Reopen in Container**, and run `pytest`. Then add your own features with `sdd new <feature> -d spec` and delete the greeting example.

Projects in other languages have the same spec and the same guarantees; their devcontainer adds the toolchain to the Python image (the sdd CLI is Python). Go and PHP projects keep sdd in `third_party/sdd/`, because those ecosystems give `vendor/` a meaning of their own. A Rust project (`--language rust`), for example:

```
my-service/
  .devcontainer/                    Dockerfile (Python for the sdd CLI + Rust), installs sdd from vendor/sdd
  vendor/sdd/                       the vendored copy of sdd: CLI and the Rust crate (src/sdd/runtimes/rust)
  Cargo.toml                        sdd as a path dev-dependency; tests/spec.rs as a harness = false test
  spec/greeting.spec.yaml           the same example feature
  src/greeting.rs                   its implementation
  tests/spec.rs                     bindings and requirement tests; `cargo test` runs them (strict)
```

```rust
fn main() -> ExitCode {
    Runner::new()
        .specs(&["spec"])
        .strict(true)
        .rule("BR-001", |row| greet(&GreetRequest { name: row.get("name") }, None)
            .map(|g| json!({ "message": g.message }))
            .map_err(|e| e.code()))
        .test("FR-001", "greet_a_person_by_name", greet_a_person_by_name)
        .run()
}

fn greet_a_person_by_name(ctx: &TestContext) -> TestResult {
    let events = FakeEvents(ctx.effects());              // test double reporting side effects
    let greeting = ctx.contract("greet")                 // validates input, output and errors
        .call(&GreetRequest { name: "Ada".into() }, |r| greet(r, Some(&events)).map_err(|e| e.code()))?;
    assert_eq!(greeting.message, "Hello, Ada!");
    ctx.effects().verify()?;                             // recorded side effects == FR-001's side_effects
    Ok(())
}
```

The runner also takes `.state_machine(name, impl sdd::StateMachine)`, `.performance(contract, factory)` and `.authorization(contract, |role, effects| ...)`, with the same checks and messages as the pytest plugin. Errors are matched by their spec `code`. Generated tests are named `feature::BR-001[1]`, `feature::order[pending]` and `feature::place_order[as-guest]`, so `cargo test BR-001` works; strict mode is not enforced on filtered runs.

To upgrade a project to a newer sdd, run `sdd vendor <project-dir>` from the newer sdd: it replaces `vendor/sdd/`.

## Spec format

One file per feature, named `<something>.spec.yaml`. Every item has a stable ID so tests can trace back to it.

| Section | Holds | IDs |
|---|---|---|
| `requirements` | behaviour: description, rationale, Given/When/Then scenarios, side effects, errors, and the contract, rules and states involved | `FR-001` |
| `contracts` | interfaces: JSON Schema input/output (inline or `$ref` to a file), raised errors | `snake_case` |
| `rules` | business rules as decision tables of concrete examples | `BR-001` |
| `states` | state machines: initial states, allowed transitions (anything unlisted is forbidden) | `snake_case` |
| `errors` | error catalog: code, condition, HTTP status, retryable | `ERR-001` |
| `security` | authentication, role → contract authorization and the error a refused call raises, sensitive fields, policies | |
| `performance` | latency/throughput budgets per contract | |

Side effects: omit `side_effects` when they are unspecified. Write `side_effects: {}` to state that there are none, so a test can assert that nothing was written, emitted or called. An event or external call must happen exactly once unless it has a `count`: a number, or `any` for at least once:

```yaml
side_effects:
  db: { orders: +1 }
  events: [OrderPlaced, { name: LinePriced, count: any }]
  external_calls:
    - { service: inventory, operation: reserve, count: any, when: once per order line }
    - { service: mailer, operation: send_receipt }        # exactly once
```

See [`examples/orders/spec/order_placement.spec.yaml`](examples/orders/spec/order_placement.spec.yaml) for a complete example, and `sdd guide` for the authoring rules.

## Testing against the spec (pytest plugin)

The plugin is installed with the package. Activate it in your project's pytest configuration:

```ini
[pytest]
sdd_specs = spec        # spec files or directories
sdd_strict = true       # fail when a spec item has no passing test (use in CI)
sdd_perf_runs = 30      # timed runs per performance budget
```

`--sdd-strict` does the same as `sdd_strict = true` from the command line. Strict mode is not enforced when tests are deselected (`-k`, `-m`), because a partial run cannot cover everything.

**Generated tests.** The plugin adds these tests from each spec. They appear under the spec file, e.g. `spec/orders.spec.yaml::BR-001[2]`:

| Generated test | Checks | Needs |
|---|---|---|
| `<contract>[schema]` | input and output are valid JSON Schema | nothing |
| `<contract>[target]` | the `target` (`module:Class.method`) imports and is callable | nothing |
| `<rule>[<row>]` | one decision-table row: outputs match, or the row's error is raised | `@rule("BR-001")` |
| `<state machine>[<state>]` | from that state, every allowed transition succeeds and every other one is refused without changing state | `@state_machine("order")` |
| `<contract>[performance]` | p50/p95/p99 latency within budget (throughput needs a load test and is not checked) | `@performance("place_order")` |
| `<contract>[as-<role>]` | one cell of the authorization matrix: an allowed role's call succeeds; a forbidden role's call raises `security.denied_error` (or `PermissionError` if unset) and, if the binding takes an `effects` recorder, has no side effects | `@authorization("place_order")` |

Bindings connect generated tests to your code. Register them in a `conftest.py` (see [`examples/orders/tests/bindings.py`](examples/orders/tests/bindings.py)). A missing binding shows up as a skipped test and an uncovered spec item.

**Hand-written tests** declare what they verify, and use two fixtures:

```python
@pytest.mark.spec("FR-001")                      # or "order-placement:FR-001" if IDs repeat across specs
def test_place_order(world, sdd_contract, sdd_effects):
    place_order = sdd_contract("place_order", world.service.place_order)
    order = place_order(request, customer_id=CUSTOMER)   # validates input, output and raised errors
    assert order.status == "pending"
    sdd_effects.verify()                         # recorded side effects == FR-001's side_effects
```

- `sdd_contract(name, fn)` returns a guard: `guard(payload, **context)` validates `payload` against the input schema, calls `fn(**context, **payload)`, validates the result against the output schema, and fails if `fn` raises an error that is not in the catalog or not declared in `raises`. Use `with guard.raises("ERR-001"):` to expect an error.
- `sdd_effects` is a recorder your test doubles report to (`effects.db("orders", +1)`, `effects.event("OrderPlaced")`, `effects.call("inventory", "reserve")`, `effects.cache_invalidated("cart:42")`). `verify()` requires an exact match with the requirement's `side_effects`: everything declared happened, as many times as declared, and nothing undeclared happened. `clear()` forgets setup effects; `assert_none()` asserts nothing happened (the check for a failure path). A requirement test that calls neither is checked automatically when it ends, against each of its requirements that declares `side_effects`; a test that does not use `sdd_effects` at all is checked against an empty recording.
- Errors are matched to the catalog by the exception's `code` attribute (the error's `code` or ID). Register `@sdd.testing.error_code` to read it differently.

A marker naming an unknown spec item is an error. After each run the plugin prints a coverage report:

```
================================ sdd spec coverage ================================
order-placement: 12/12 spec items covered
```

`examples/orders` is a complete working project: implementation, fakes, bindings and tests. Run `pytest` inside it.

## Working with LLMs (including small local models)

The tooling keeps each task small:

- **`sdd new`** gives the model a valid skeleton to fill in, so it never has to invent the structure.
- **`sdd guide`** prints a one-page set of rules plus a small complete example, meant for a system prompt.
- **`sdd validate`** reports precise errors (`requirements.FR-001.errors refers to undefined error ERR-007`) for the model to fix in a loop.
- **`sdd context <spec> <ID>...`** prints only what one task needs: a requirement plus its contract, rules, states, errors, authorization and budget. Asking for a contract also includes every requirement that uses it. The output is itself a valid spec (`--format md` renders it as Markdown).

Recommended loop: author one section at a time (errors, contracts, rules, states, requirements, security, performance), validating after each; implement and test one requirement at a time from `sdd context`.

## Layout

```
src/sdd/
  model.py       Pydantic models: the spec format itself
  loader.py      discovery, $ref resolution, validation errors
  render.py      Markdown rendering (filters for tables and diagrams)
  templates/     Jinja templates for the generated docs; languages/<name>/ for each language
  context.py     spec slicing for `sdd context`
  schema.py      JSON Schema export
  guide.md       authoring guide printed by `sdd guide` (+ each language's guide.md)
  languages.py   the language registry (templates/languages/*/language.toml)
  cli.py         `sdd` command
  export.py      `sdd export`: the JSON document language runtimes read
  scaffold.py    `sdd init` / `sdd vendor`
  runtimes/      test runtimes for the other languages (rust, javascript, jvm, dotnet, cpp, php, go, ruby)
  index.py       cross-spec ID lookup
  testing.py     test API: bindings, Effects recorder, ContractGuard
  pytest_plugin.py  generated tests, markers, fixtures, coverage report
examples/orders/ a working project: spec, implementation, bindings and tests
schema/          generated JSON Schema for editors
Dockerfile       the `sdd` command-line image (scripts/sdd builds and runs it)
LICENSE          MIT-0
install.sh       installs the `sdd` command (Docker wrapper) on any machine
scripts/         sdd: any sdd command through Docker, built from this repo; new-project.sh: `sdd init` anywhere;
                 check-language.sh: one language end to end
tests/           tests for the framework itself
```

## License

[MIT No Attribution](LICENSE) (MIT-0): use, copy, modify and ship sdd however you like, with no notice to keep. Projects created by `sdd init`, including their vendored copy of sdd, carry no license requirement.
