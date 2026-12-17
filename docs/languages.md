# Languages

The usual test command of each language looks at the side effects by itself. `sdd test` runs the same command. Refer to [Testing](testing.md).

| `--language` | Runtime | Test command |
|---|---|---|
| `javascript` | node:test | `npm test` |
| `python` | pytest plugin | `pytest` |
| `typescript` | node:test | `npm test` |
| `java` | JUnit | `mvn -B -ntp test` |
| `csharp` | NUnit | `dotnet test` |
| `cpp` | GoogleTest | CMake, then the test binary |
| `c` | GoogleTest | CMake, then the test binary |
| `php` | PHPUnit | `vendor/bin/phpunit` |
| `go` | `testing` | `go test -v ./...` |
| `rust` | libtest-mimic | `cargo test` |
| `kotlin` | JUnit | `mvn -B -ntp test` |
| `ruby` | RSpec | `bundle exec rspec` |

## Tests that run in parallel

The test runner of the language decides if tests run in parallel. The results of sdd are the same in all cases.

| Language | Default | To run more tests in parallel |
|---|---|---|
| Python | One after the other | `pytest -n auto`, with pytest-xdist |
| JavaScript, TypeScript | Test files in parallel | Use more test files |
| Java, Kotlin | One after the other | `.parallel(true)` on the runner, and parallel tests in JUnit |
| C# | One after the other | `[Parallelizable(ParallelScope.All)]` on the class |
| C, C++ | One after the other | `--jobs N` on the test binary |
| PHP | One after the other | ParaTest, with `--functional` |
| Go | Packages in parallel | `ctx.Parallel()` in the test |
| Rust | In parallel | Nothing |
| Ruby | One after the other | The gem `parallel_tests`. Each process has its own coverage report, without strict mode. |

When the runner uses threads (Java, Kotlin, C#, Go and Rust), only the tests of commands and servers run beside each other. A test that calls a function runs alone in its process.

## How it works

The sdd command is in Python. It reads and validates the specs for all languages. `sdd export` gives the specs as JSON. The runtime of each language reads this JSON and runs the tests. During `sdd test`, the runtime tells sdd which contract a test uses. sdd uses the interface, and looks at the side effects. Thus, all languages have the same checks. Refer to [the session protocol](development.md#the-session-protocol).

Each project keeps a copy of sdd in `vendor/sdd/`. Go and PHP use `third_party/sdd/`, because `vendor/` has a different function in these languages.

## Add a language

1. Add a directory `src/sdd/templates/languages/<name>/`. Use an existing language as a model.
2. If no runtime is applicable, add one in `src/sdd/runtimes/<name>/`.
3. Run `scripts/check-language.sh <name>`.
