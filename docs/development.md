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

## Publish the image

1. Set the version in `pyproject.toml` and in `install.sh` (`SDD_VERSION`).
2. Run:

   ```bash
   docker login ghcr.io
   docker buildx build --platform linux/amd64,linux/arm64 \
     -t ghcr.io/OWNER/sdd:0.1.0 -t ghcr.io/OWNER/sdd:latest --push .
   ```

## Layout

| Path | Contents |
|---|---|
| `src/sdd/` | The sdd command and the Python runtime |
| `src/sdd/runtimes/` | The runtimes for the other languages |
| `src/sdd/templates/languages/` | The project templates of each language |
| `examples/orders/` | A complete Python project |
| `schema/` | The JSON Schema of the spec format |
| `scripts/` | Docker scripts |
| `tests/` | The tests of sdd |
