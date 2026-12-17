# Commands

| Command | Action |
|---|---|
| `sdd init <dir> [--language <name>]` | Make a project. The default language is Python. |
| `sdd new <feature> --kind <kind> -d spec` | Make a spec skeleton that is valid. `kind` tells who uses the feature. Refer to [Spec format](spec-format.md#contracts). |
| `sdd validate <specs>` | Validate specs. |
| `sdd render <specs> -o docs` | Write Markdown. Add `--check` to fail when the docs are not current. |
| `sdd context <spec> <ID>...` | Show only the parts of a spec that one task needs. |
| `sdd test [-- <command>]` | Run the tests of the project, and look at their side effects. Refer to [Testing](testing.md#side-effects). Use it in the devcontainer. |
| `sdd guide` | Show the authoring rules and an example. |
| `sdd export <specs>` | Show the validated specs as JSON. The runtimes read it. |
| `sdd exchange <specs>` | Use an interface and examine the result. Input and output are JSON. The runtimes use it. |
| `sdd schema -o <file>` | Write the JSON Schema of the spec format. |
| `sdd vendor <dir>` | Replace the copy of sdd in a project with this version. |

## Docker wrapper

The `sdd` command runs in Docker. It mounts the current directory only. Thus, all paths must be in the current directory.

To change the install, set these variables before you run `install.sh`:

- `SDD_INSTALL_DIR`: the directory for the command. The default is `~/.local/bin`.
- `SDD_VERSION` or `SDD_IMAGE`: the image to use.

## Work with an LLM

Give the LLM small tasks:

1. Give it the output of `sdd guide`.
2. Make a skeleton with `sdd new`.
3. Write one section at a time. Run `sdd validate` after each section, and give the errors to the LLM.
4. Do one requirement at a time. Give the LLM the output of `sdd context <spec> <ID>`.
