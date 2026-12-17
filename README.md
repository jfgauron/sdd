# sdd

sdd is a spec-driven development framework. A YAML spec is the source of truth for a feature. sdd uses the spec to:

- validate the spec. A spec describes the interface that the user touches: a command, HTTP, GraphQL or gRPC requests, events, files or functions,
- write the Markdown documentation,
- make and check the tests. The build fails when a spec item has no passing test,
- find the side effects. During the tests, sdd looks at the program from outside. The test fails if the program writes a file, calls a service or changes a database, and the spec does not tell that.

sdd supports 12 languages: JavaScript, Python, TypeScript, Java, C#, C++, C, PHP, Go, Rust, Kotlin and Ruby.

## Install

You need only Docker.

```bash
curl -fsSL https://raw.githubusercontent.com/jfgauron/sdd/main/install.sh | bash
```

## Use

1. Make a project:

   ```bash
   sdd init my-service --language go
   ```

2. Open `my-service` in VS Code. Select **Reopen in Container**. The container has the toolchain and sdd.
3. Write a spec for each feature:

   ```bash
   sdd new order-placement --kind http -d spec
   sdd validate spec
   ```

4. Write the code and the tests. A test uses the real interface, and checks the answer:

   ```go
   func placeOrder(ctx *sdd.Context) error {
   	_, err := ctx.Interface("place_order", sdd.At{}).Use(sdd.Input{"body": order}).Expect("201")
   	return err
   }
   ```

   Run the tests:

   ```bash
   go test ./...
   ```

5. Write the documentation:

   ```bash
   sdd render spec -o docs
   ```

The project contains a copy of sdd. It does not need this repository.

## Limits

- sdd can look at side effects only on Linux, because it uses `strace`. On macOS and Windows, use the devcontainer.
- A change in the memory of the program is not a side effect for sdd.
- sdd sees only the code that a test runs.

Refer to [Testing](docs/testing.md#limits) for all the limits.

## Documentation

- [Spec format](docs/spec-format.md)
- [Testing](docs/testing.md)
- [Commands](docs/commands.md)
- [Languages](docs/languages.md)
- [Development of sdd](docs/development.md)

## License

[MIT-0](LICENSE). You can use sdd for all purposes. You do not have to keep a notice.
