# Languages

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

## How it works

The sdd command is in Python. It reads and validates the specs for all languages. `sdd export` gives the specs as JSON. The runtime of each language reads this JSON and runs the tests.

Each project keeps a copy of sdd in `vendor/sdd/`. Go and PHP use `third_party/sdd/`, because `vendor/` has a different function in these languages.

## Add a language

1. Add a directory `src/sdd/templates/languages/<name>/`. Use an existing language as a model.
2. If no runtime is applicable, add one in `src/sdd/runtimes/<name>/`.
3. Run `scripts/check-language.sh <name>`.
