# sdd

sdd is a spec-driven development framework. A YAML spec is the source of truth for a feature. sdd uses the spec to:

- validate the spec,
- write the Markdown documentation,
- make and check the tests. The build fails when a spec item has no passing test.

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
   sdd new order-placement -d spec
   sdd validate spec
   ```

4. Write the code and the tests. Run the tests with the language test command, for example `go test ./...`.
5. Write the documentation:

   ```bash
   sdd render spec -o docs
   ```

The project contains a copy of sdd. It does not need this repository.

## Documentation

- [Spec format](docs/spec-format.md)
- [Testing](docs/testing.md)
- [Commands](docs/commands.md)
- [Languages](docs/languages.md)
- [Development of sdd](docs/development.md)

## License

[MIT-0](LICENSE). You can use sdd for all purposes. You do not have to keep a notice.
