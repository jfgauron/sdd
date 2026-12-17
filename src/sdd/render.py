"""Render specs as human-readable Markdown.

The YAML spec is the source of truth; the Markdown is generated and never edited.
Simple layout lives in the Jinja templates; fiddly table/diagram building lives here.
"""

from __future__ import annotations

import functools
import json
import os
import re
from pathlib import Path
from typing import Any

import jinja2

from .contracts import TextRule, split_parameter
from .loader import SpecError
from .model import BusinessRule, Scenario, Spec, StateMachine

_CONSTRAINTS = (
    ("minimum", ">= {}"),
    ("exclusiveMinimum", "> {}"),
    ("maximum", "<= {}"),
    ("exclusiveMaximum", "< {}"),
    ("multipleOf", "multiple of {}"),
    ("minLength", "min length {}"),
    ("maxLength", "max length {}"),
    ("pattern", "matches `{}`"),
    ("format", "format {}"),
    ("minItems", "min items {}"),
    ("maxItems", "max items {}"),
)


def render_markdown(spec: Spec, source: str = "") -> str:
    text = _environment().get_template("spec.md.j2").render(spec=spec, source=source)
    return _tidy(text)


def render_all(specs: list[tuple[Path, Spec]], out_dir: Path) -> dict[str, str]:
    """Render every spec plus an index. Returns {filename: markdown}."""
    outputs: dict[str, str] = {}
    entries = []
    for path, spec in specs:
        name = f"{spec.feature}.md"
        if name in outputs:
            raise SpecError(path, f"duplicate feature '{spec.feature}'")
        source = Path(os.path.relpath(path.resolve(), out_dir.resolve())).as_posix()
        outputs[name] = render_markdown(spec, source=source)
        entries.append((name, spec))
    entries.sort(key=lambda entry: entry[1].feature)
    index = _environment().get_template("index.md.j2").render(entries=entries)
    outputs["index.md"] = _tidy(index)
    return outputs


def render_new_spec(feature: str, title: str, filename: str, kind: str) -> str:
    return render_template(
        "new.spec.yaml.j2", feature=feature, title=title, filename=filename, kind=kind
    )


def render_template(template: str, /, **context: Any) -> str:
    return _environment().get_template(template).render(**context)


def _tidy(text: str) -> str:
    return re.sub(r"\n{3,}", "\n\n", text).strip() + "\n"


@functools.cache
def _environment() -> jinja2.Environment:
    env = jinja2.Environment(
        loader=jinja2.PackageLoader("sdd", "templates"),
        trim_blocks=True,
        lstrip_blocks=True,
        keep_trailing_newline=True,
        undefined=jinja2.StrictUndefined,
        autoescape=False,
    )
    env.filters.update(
        authz_matrix=authz_matrix,
        code=lambda value: f"`{value}`",
        contract_link=contract_link,
        decision_table=decision_table,
        delta=delta,
        times=times,
        error_link=error_link,
        md_cell=md_cell,
        mermaid_states=mermaid_states,
        outcome_text=outcome_text,
        parameter_rows=parameter_rows,
        ms=lambda v: "—" if v is None else f"{v:g} ms",
        rps=lambda v: "—" if v is None else f"{v:g} req/s",
        rule_link=lambda rule_id: f"[{rule_id}](#{rule_id.lower()})",
        state_link=lambda name: f"[`{name}`](#state-{name})",
        yaml_str=lambda value: json.dumps(value, ensure_ascii=False),
        scenario=scenario,
        schema_rows=schema_rows,
        type_label=type_label,
    )
    return env


# --- filters ------------------------------------------------------------------


def md_cell(value: Any) -> str:
    text = "" if value is None else str(value)
    return text.strip().replace("|", "\\|").replace("\n", " ")


def error_link(error_id: str) -> str:
    return f"[{error_id}](#{error_id.lower()})"


def contract_link(name: str) -> str:
    return f"[`{name}`](#contract-{name})"


def times(count: int | str) -> str:
    """How many times an event or call happens: once, twice, 3 times, at least once."""
    return {1: "once", 2: "twice", "any": "at least once"}.get(count, f"{count} times")


def delta(change: int | str) -> str:
    if isinstance(change, int):
        return f"{change:+d} row" + ("" if abs(change) == 1 else "s")
    return str(change)


def scenario(sc: Scenario) -> str:
    lines = []
    for keyword, steps in (("Given", sc.given), ("When", sc.when), ("Then", sc.then)):
        for i, step in enumerate(steps):
            lines.append(f"- **{keyword if i == 0 else 'And'}** {step}")
    return "\n".join(lines)


def type_label(schema: Any) -> str:
    if not isinstance(schema, dict):
        return "any"
    kind = schema.get("type")
    if kind == "array":
        return f"{type_label(schema.get('items'))}[]"
    if isinstance(kind, list):
        return " | ".join(kind)
    if kind:
        return kind
    for key in ("oneOf", "anyOf"):
        if key in schema:
            return " | ".join(type_label(s) for s in schema[key])
    if "enum" in schema:
        return "enum"
    if "$ref" in schema:
        return schema["$ref"]
    return "any"


def _constraints(schema: dict[str, Any]) -> list[str]:
    parts = []
    if "enum" in schema:
        parts.append("one of " + ", ".join(f"`{v}`" for v in schema["enum"]))
    if "const" in schema:
        parts.append(f"always `{schema['const']}`")
    for key, template in _CONSTRAINTS:
        if key in schema:
            parts.append(template.format(schema[key]))
    items = schema.get("items")
    if schema.get("type") == "array" and isinstance(items, dict) and items.get("type") != "object":
        parts.extend(f"each item {p}" for p in _constraints(items))
    if "default" in schema:
        parts.append(f"default `{json.dumps(schema['default'])}`")
    return parts


def schema_rows(schema: Any, prefix: str = "") -> list[dict[str, Any]]:
    """Flatten a JSON Schema object into table rows; nested fields use dotted paths."""
    if not isinstance(schema, dict):
        return []
    rows = []
    required = set(schema.get("required", []))
    for name, prop in schema.get("properties", {}).items():
        path = f"{prefix}{name}"
        rows.append(
            {
                "name": path,
                "type": type_label(prop),
                "required": name in required,
                "constraints": "; ".join(_constraints(prop)),
                "description": prop.get("description", ""),
            }
        )
        if prop.get("type") == "object":
            rows.extend(schema_rows(prop, f"{path}."))
        elif prop.get("type") == "array" and isinstance(prop.get("items"), dict):
            rows.extend(schema_rows(prop["items"], f"{path}[]."))
    return rows


def parameter_rows(parameters: dict[str, Any], required: bool = False) -> list[dict[str, Any]]:
    """Table rows for named parameters: options, headers, query values..."""
    split = {name: split_parameter(schema) for name, schema in parameters.items()}
    return schema_rows(
        {
            "properties": {name: schema for name, (schema, _) in split.items()},
            "required": [name for name, (_, needed) in split.items() if needed or required],
        }
    )


def outcome_text(outcome: Any) -> str:
    """One table cell: what an outcome means, and what its text outputs hold."""
    parts = [outcome.description.strip()] if outcome.description else []
    if outcome.invalid_input:
        parts.append("Answers input that the contract does not allow.")
    for name in ("stdout", "stderr"):
        rule = getattr(outcome, name, "any")
        if rule == "empty":
            parts.append(f"{name}: empty.")
        elif isinstance(rule, TextRule):
            parts.append(f"{name}: {_text_rule(rule)}.")
    return " ".join(parts) or "—"


def _text_rule(rule: TextRule) -> str:
    parts = []
    if rule.equals is not None:
        parts.append(f"exactly `{json.dumps(rule.equals, ensure_ascii=False)}`")
    if rule.contains:
        parts.append("contains " + " and ".join(f"`{text}`" for text in rule.contains))
    if rule.pattern is not None:
        parts.append(f"matches `{rule.pattern}`")
    if rule.is_json is not None:
        parts.append("JSON, as below")
    return ", ".join(parts)


def decision_table(rule: BusinessRule) -> str:
    columns = rule.columns
    header = [col if col in rule.inputs else f"→ {col}" for col in columns]
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(columns)]
    for row in rule.decision_table:
        cells = []
        for col in columns:
            value = row.get(col)
            if value is None:
                cells.append("—")
            elif col == "error":
                cells.append(error_link(str(value)))
            elif isinstance(value, bool):
                cells.append(str(value).lower())
            else:
                cells.append(md_cell(value))
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def mermaid_states(machine: StateMachine) -> str:
    lines = ["stateDiagram-v2"]
    lines.extend(f"    [*] --> {state}" for state in machine.initial)
    for src, targets in machine.transitions.items():
        lines.extend(f"    {src} --> {target}" for target in targets)
        if not targets:
            lines.append(f"    {src} --> [*]")
    return "\n".join(lines)


def authz_matrix(spec: Spec) -> str:
    contracts = spec.role_contracts()
    lines = [
        "| Role | " + " | ".join(f"`{c}`" for c in contracts) + " |",
        "|---|" + "---|" * len(contracts),
    ]
    for role, allowed in spec.security.authz.items():
        marks = ["✅" if c in allowed else "❌" for c in contracts]
        lines.append(f"| {role} | " + " | ".join(marks) + " |")
    return "\n".join(lines)
