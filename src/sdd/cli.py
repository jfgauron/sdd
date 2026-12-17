"""Command line: `sdd init | new | validate | context | render | schema | guide | ...`."""

from __future__ import annotations

import argparse
import json
import re
import sys
from importlib import resources
from pathlib import Path

from . import __version__
from .context import known_ids, slice_spec, to_yaml
from .contracts import KINDS
from .languages import detect as detect_language
from .languages import get as get_language
from .languages import languages
from .loader import SpecError, discover, load_spec
from .render import render_all, render_markdown, render_new_spec, render_template
from .schema import spec_json_schema_text


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="sdd", description="Spec-driven development tools.")
    sub = parser.add_subparsers(dest="command", required=True)

    init = sub.add_parser(
        "init", help="Create a self-contained project that uses sdd (sdd is copied into it)."
    )
    init.add_argument("dir", nargs="?", type=Path, default=Path("."), help="Project directory.")
    init.add_argument("--name", help="Project name (default: the directory name).")
    init.add_argument(
        "--language", choices=list(languages()), default="python", help="Project language."
    )
    init.add_argument("--force", action="store_true", help="Overwrite existing files.")
    init.set_defaults(func=_init)

    vendor = sub.add_parser(
        "vendor", help="Replace a project's vendor/sdd with a copy of this sdd (to upgrade)."
    )
    vendor.add_argument("dir", nargs="?", type=Path, default=Path("."), help="Project directory.")
    vendor.set_defaults(func=_vendor)

    new = sub.add_parser("new", help="Create a skeleton spec for a feature.")
    new.add_argument("feature", help="Feature name in kebab-case, e.g. order-placement.")
    new.add_argument(
        "--kind",
        choices=list(KINDS),
        required=True,
        help="Who uses the feature, and how. " + "; ".join(f"{k}: {v}" for k, v in KINDS.items()),
    )
    new.add_argument("-d", "--dir", type=Path, default=Path("spec"), help="Target directory.")
    new.add_argument("--title", help="Human title (default: derived from the feature name).")
    new.add_argument("--force", action="store_true", help="Overwrite an existing file.")
    new.set_defaults(func=_new)

    validate = sub.add_parser("validate", help="Validate spec files.")
    validate.add_argument("paths", nargs="+", type=Path, help="Spec files or directories.")
    validate.set_defaults(func=_validate)

    context = sub.add_parser(
        "context", help="Print the smallest self-contained part of a spec needed for some IDs."
    )
    context.add_argument("spec", type=Path, help="Spec file.")
    context.add_argument("ids", nargs="+", help="FR-/BR-/ERR- IDs, contract or state names.")
    context.add_argument("--format", choices=["yaml", "md"], default="yaml")
    context.set_defaults(func=_context)

    render = sub.add_parser("render", help="Render specs as Markdown.")
    render.add_argument("paths", nargs="+", type=Path, help="Spec files or directories.")
    render.add_argument(
        "-o", "--out", type=Path, default=Path("docs/spec"), help="Output directory."
    )
    render.add_argument("--check", action="store_true", help="Fail if the output is out of date.")
    render.set_defaults(func=_render)

    schema = sub.add_parser("schema", help="Export the spec format as JSON Schema.")
    schema.add_argument("-o", "--out", type=Path, help="Output file (default: stdout).")
    schema.add_argument("--check", action="store_true", help="Fail if --out is out of date.")
    schema.set_defaults(func=_schema)

    export = sub.add_parser(
        "export", help="Print validated specs as JSON (read by the language runtimes)."
    )
    export.add_argument("paths", nargs="+", type=Path, help="Spec files or directories.")
    export.add_argument("-o", "--out", type=Path, help="Output file (default: stdout).")
    export.set_defaults(func=_export)

    exchange = sub.add_parser(
        "exchange",
        help="Use an interface and judge its answer, as JSON (used by the language runtimes).",
    )
    exchange.add_argument("paths", nargs="*", type=Path, help="Spec files or directories.")
    exchange.set_defaults(func=_exchange)

    test = sub.add_parser(
        "test",
        help="Run the tests, and see every side effect of the tested code.",
        description="Runs the test command of the project's language, or the one after `--`.",
    )
    test.add_argument("--wiring", type=Path, help="Default: tests/wiring.yaml or wiring.yaml.")
    test.add_argument("words", nargs="*", metavar="-- command", help="The test command.")
    test.set_defaults(func=_test)

    guide = sub.add_parser("guide", help="Print the spec authoring guide (for people and LLMs).")
    guide.add_argument(
        "--language",
        choices=list(languages()),
        help="Language for the testing section (default: detected from the current "
        "directory, else python).",
    )
    guide.set_defaults(func=_guide)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except SpecError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:  # for example, no permission to write in the directory
        print(f"error: {exc}", file=sys.stderr)
        return 1


def _init(args: argparse.Namespace) -> int:
    from .scaffold import project_files, write_files

    lang = get_language(args.language)
    target = args.dir.resolve()
    name = args.name or target.name
    try:
        written = write_files(target, project_files(name, args.language), force=args.force)
    except (ValueError, FileExistsError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    for path in written:
        rel = path.relative_to(target).as_posix()
        if not rel.startswith(f"{lang.vendor_dir}/"):
            print(f"wrote {rel}")
    print(f"wrote {lang.vendor_dir}/ (a copy of sdd {__version__})")
    print(
        f"\nCreated {lang.title} project '{name}' in {target}. It is self-contained.\n"
        "Next: open it in VS Code, choose 'Reopen in Container', then run "
        "`sdd test`."
    )
    return 0


def _vendor(args: argparse.Namespace) -> int:
    from .scaffold import find_vendor_dir, refresh_vendor

    target = args.dir.resolve()
    vendor_dir = find_vendor_dir(target)
    if vendor_dir is None:
        print(f"error: {target} has no vendored sdd (not made by `sdd init`)", file=sys.stderr)
        return 1
    refresh_vendor(target, vendor_dir)
    print(f"replaced {target / vendor_dir} with sdd {__version__}")
    print(f"Rebuild the devcontainer (or run `pip install ./{vendor_dir}`) to use it.")
    return 0


def _new(args: argparse.Namespace) -> int:
    if not re.fullmatch(r"[a-z][a-z0-9-]*", args.feature):
        print("error: feature must be kebab-case, e.g. order-placement", file=sys.stderr)
        return 2
    path = args.dir / f"{args.feature.replace('-', '_')}.spec.yaml"
    if path.exists() and not args.force:
        print(f"error: {path} already exists (use --force to overwrite)", file=sys.stderr)
        return 1
    title = args.title or args.feature.replace("-", " ").capitalize()
    args.dir.mkdir(parents=True, exist_ok=True)
    text = render_new_spec(args.feature, title, path.as_posix(), args.kind)
    path.write_text(text, encoding="utf-8")
    print(f"wrote {path}")
    proto = path.with_name(f"{args.feature.replace('-', '_')}.proto")
    if args.kind == "grpc" and not proto.exists():
        proto.write_text(render_template("new.proto.j2"), encoding="utf-8")
        print(f"wrote {proto}")
    return 0


def _context(args: argparse.Namespace) -> int:
    spec = load_spec(args.spec)
    try:
        sliced = slice_spec(spec, args.ids)
    except KeyError as exc:
        known = ", ".join(known_ids(spec))
        print(f"error: unknown id {exc} in {args.spec}. Known: {known}", file=sys.stderr)
        return 2
    if args.format == "md":
        sys.stdout.write(render_markdown(sliced, source=args.spec.as_posix()))
    else:
        ids = " ".join(args.ids)
        sys.stdout.write(f"# Context for {ids} from {args.spec.as_posix()} (sdd context).\n")
        sys.stdout.write(to_yaml(sliced))
    return 0


def _guide(args: argparse.Namespace) -> int:
    lang = get_language(args.language) if args.language else detect_language(Path.cwd())
    lang = lang or get_language("python")
    text = resources.files("sdd").joinpath("guide.md").read_text(encoding="utf-8")
    text += "\n" + lang.guide
    sys.stdout.write(text)
    return 0


def _export(args: argparse.Namespace) -> int:
    from .export import export_text

    text = export_text(args.paths)
    if args.out is None:
        sys.stdout.write(text)
    else:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
    return 0


def _exchange(args: argparse.Namespace) -> int:
    from .exchange import answer

    loaded = [(path, load_spec(path)) for path in discover(args.paths)]
    specs = {spec.feature: (path, spec) for path, spec in loaded}
    json.dump(answer(specs, json.load(sys.stdin)), sys.stdout, ensure_ascii=False)
    return 0


def _test(args: argparse.Namespace) -> int:
    from .session import run
    from .wiring import WiringError, find_wiring, load_wiring

    words = args.words
    if not words:
        lang = detect_language(Path.cwd())
        if lang is None:
            print("error: give the test command: sdd test -- <command>", file=sys.stderr)
            return 2
        words = ["sh", "-c", lang.test_command]
    try:
        return run(words, load_wiring(args.wiring) if args.wiring else find_wiring(Path.cwd()))
    except WiringError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


def _validate(args: argparse.Namespace) -> int:
    files = discover(args.paths)
    if not files:
        print("error: no spec files found (expected *.spec.yaml)", file=sys.stderr)
        return 2
    failures = 0
    for path in files:
        try:
            spec = load_spec(path)
        except SpecError as exc:
            print(f"FAIL {exc}", file=sys.stderr)
            failures += 1
        else:
            counts = f"{len(spec.requirements)} requirements, {len(spec.contracts)} contracts"
            print(f"ok   {path} ({counts})")
    return 1 if failures else 0


def _render(args: argparse.Namespace) -> int:
    files = discover(args.paths)
    if not files:
        print("error: no spec files found (expected *.spec.yaml)", file=sys.stderr)
        return 2
    outputs = render_all([(path, load_spec(path)) for path in files], args.out)
    if args.check:
        stale = [name for name, text in outputs.items() if _differs(args.out / name, text)]
        if stale:
            print(
                f"out of date in {args.out}: {', '.join(stale)}. Run `sdd render`.", file=sys.stderr
            )
            return 1
        print(f"{args.out} is up to date")
        return 0
    args.out.mkdir(parents=True, exist_ok=True)
    for name, text in outputs.items():
        (args.out / name).write_text(text, encoding="utf-8")
        print(f"wrote {args.out / name}")
    return 0


def _schema(args: argparse.Namespace) -> int:
    text = spec_json_schema_text()
    if args.check:
        if args.out is None:
            print("error: --check needs --out", file=sys.stderr)
            return 2
        if _differs(args.out, text):
            print(f"{args.out} is out of date. Run `sdd schema -o {args.out}`.", file=sys.stderr)
            return 1
        print(f"{args.out} is up to date")
        return 0
    if args.out is None:
        sys.stdout.write(text)
    else:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
        print(f"wrote {args.out}")
    return 0


def _differs(path: Path, text: str) -> bool:
    return not path.is_file() or path.read_text(encoding="utf-8") != text


if __name__ == "__main__":
    raise SystemExit(main())
