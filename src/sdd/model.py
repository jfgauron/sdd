"""The SDD spec format.

These Pydantic models are the single definition of what a spec file may contain.
They validate YAML specs, give the renderer (and later the pytest plugin) typed
objects, and export the JSON Schema that editors use for autocomplete.
"""

from __future__ import annotations

import re
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

from .contracts import Contract, HttpContract
from .files import ACTIONS
from .types import ErrorCode, ErrorId, FeatureSlug, Name, RequirementId, RuleId, StringList


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Scenario(_Model):
    """A concrete example of a requirement, in Given/When/Then form."""

    name: str | None = None
    given: StringList
    when: StringList
    then: StringList


# How many times an event or external call must happen: a number, or "any" (at least once).
Count = Annotated[int, Field(ge=1)] | Literal["any"]
COUNT_DESCRIPTION = "How many times: a number (default 1), or 'any' for at least once."


class EventEffect(_Model):
    """An event that must be emitted `count` times."""

    name: str
    count: Count = Field(default=1, description=COUNT_DESCRIPTION)


class ExternalCall(_Model):
    """A call to a system outside this feature's boundary."""

    service: str
    operation: str
    count: Count = Field(default=1, description=COUNT_DESCRIPTION)
    when: str | None = Field(
        default=None,
        description="The condition, in words, e.g. 'per order line'. Not checked by tests.",
    )


def _check_file_path(path: str) -> str:
    if path.startswith("/") or ".." in path.split("/"):
        raise ValueError(f"'{path}' must be in the directory of the project, or start with '~/'")
    return path


FilePath = Annotated[str, Field(min_length=1), AfterValidator(_check_file_path)]


class FileEffects(_Model):
    """Files that change. Each entry must match a file, and each file must match an entry.

    Paths are relative to the directory of the project, or start with `~/` for the home
    directory. `*` is a part of a name, and so is a placeholder such as `{day}`; `**` is
    anything, also in directories below.
    """

    created: list[FilePath] = Field(default_factory=list)
    changed: list[FilePath] = Field(default_factory=list)
    deleted: list[FilePath] = Field(default_factory=list)

    def globs(self) -> dict[str, list[str]]:
        """The paths with `*` for each placeholder."""
        return {
            action: [re.sub(r"\{[^{}]+\}", "*", path) for path in getattr(self, action)]
            for action in ACTIONS
        }


class SideEffects(_Model):
    """Observable effects beyond the return value. An empty object means: no side effects."""

    db: dict[str, int | str] = Field(
        default_factory=dict,
        description=(
            "Table/collection -> expected change: a row delta such as +1, "
            "or a word such as 'updated'."
        ),
    )
    events: list[str | EventEffect] = Field(
        default_factory=list,
        description=(
            "Events that must be emitted: a name (exactly once), or {name, count} "
            "where count is a number or 'any' (at least once)."
        ),
    )
    external_calls: list[ExternalCall] = Field(default_factory=list)
    files: FileEffects = Field(default_factory=FileEffects)
    cache_set: list[str] = Field(default_factory=list, description="Cache keys written.")
    cache_invalidated: list[str] = Field(
        default_factory=list, description="Cache keys invalidated."
    )

    @model_validator(mode="after")
    def _check_duplicates(self) -> SideEffects:
        names = [event.name for event in self.expected_events()]
        for name in sorted({n for n in names if names.count(n) > 1}):
            raise ValueError(f"event `{name}` is listed twice: give it a count instead")
        calls = [(c.service, c.operation) for c in self.external_calls]
        for service, operation in sorted({c for c in calls if calls.count(c) > 1}):
            raise ValueError(
                f"external call `{service}.{operation}` is listed twice: give it a count instead"
            )
        return self

    def expected_events(self) -> list[EventEffect]:
        """The events, with the short form (a bare name) expanded to count 1."""
        return [EventEffect(name=e) if isinstance(e, str) else e for e in self.events]

    def is_empty(self) -> bool:
        return not (
            self.db
            or self.events
            or self.external_calls
            or any(self.files.globs().values())
            or self.cache_set
            or self.cache_invalidated
        )


class Requirement(_Model):
    """A functional requirement: detailed expected behaviour."""

    title: str
    description: str = Field(description="Markdown.")
    priority: Literal["must", "should", "could"] = "must"
    rationale: str | None = Field(
        default=None, description="Why this requirement exists. Markdown."
    )
    contract: Name | None = Field(
        default=None, description="The contract this requirement exercises."
    )
    rules: list[RuleId] = Field(
        default_factory=list, description="Business rules this requirement applies."
    )
    states: list[Name] = Field(
        default_factory=list, description="State machines this requirement moves through."
    )
    scenarios: list[Scenario] = Field(min_length=1)
    side_effects: SideEffects | None = Field(
        default=None, description="Omit if unspecified; use {} to state there are none."
    )
    errors: list[ErrorId] = Field(default_factory=list)


class BusinessRule(_Model):
    """A rule expressed as a decision table of concrete examples."""

    title: str
    description: str
    inputs: list[str] = Field(min_length=1)
    outputs: list[str] = Field(min_length=1)
    decision_table: list[dict[str, Any]] = Field(
        min_length=1, description="One row per example. Keys are inputs, outputs, or 'error'."
    )

    @model_validator(mode="after")
    def _check_rows(self) -> BusinessRule:
        allowed = {*self.inputs, *self.outputs, "error"}
        for i, row in enumerate(self.decision_table, start=1):
            missing = [k for k in self.inputs if k not in row]
            if missing:
                raise ValueError(f"decision_table row {i} is missing inputs: {', '.join(missing)}")
            unknown = sorted(set(row) - allowed)
            if unknown:
                raise ValueError(
                    f"decision_table row {i} has undeclared columns: {', '.join(unknown)} "
                    "(declare them in inputs or outputs)"
                )
        return self

    @property
    def columns(self) -> list[str]:
        cols = [*self.inputs, *self.outputs]
        if any("error" in row for row in self.decision_table):
            cols.append("error")
        return cols


class StateMachine(_Model):
    """Allowed state transitions. Any transition not listed is forbidden."""

    description: str | None = None
    initial: StringList
    transitions: dict[str, list[str]] = Field(
        min_length=1, description="State -> states it may move to. Terminal states map to []."
    )

    @model_validator(mode="after")
    def _check_states(self) -> StateMachine:
        states = set(self.transitions)
        for state in self.initial:
            if state not in states:
                raise ValueError(f"initial state '{state}' is not declared in transitions")
        for src, targets in self.transitions.items():
            for target in targets:
                if target not in states:
                    raise ValueError(
                        f"transition {src} -> {target}: '{target}' is not a declared state "
                        "(declare it with [] if it is terminal)"
                    )
        return self

    @property
    def terminal(self) -> list[str]:
        return [state for state, targets in self.transitions.items() if not targets]


class ErrorDef(_Model):
    """An entry in the error catalog."""

    title: str
    code: ErrorCode
    when: str = Field(description="The condition that produces this error.")
    http_status: int | None = Field(default=None, ge=100, le=599)
    retryable: bool = False


class Security(_Model):
    authentication: str | None = None
    authz: dict[str, list[Name]] = Field(
        default_factory=dict,
        description="Role -> contracts it may invoke. Anything not listed is denied.",
    )
    sensitive_fields: list[str] = Field(
        default_factory=list,
        description="Fields that must never appear in logs, events or error messages.",
    )
    denied_error: ErrorId | None = Field(
        default=None,
        description="The catalog error raised when a role calls a contract it may not call.",
    )
    policies: list[str] = Field(default_factory=list, description="Other security requirements.")

    def is_empty(self) -> bool:
        return not (
            self.authentication
            or self.authz
            or self.sensitive_fields
            or self.policies
            or self.denied_error
        )


class PerformanceBudget(_Model):
    p50_ms: float | None = Field(default=None, gt=0)
    p95_ms: float | None = Field(default=None, gt=0)
    p99_ms: float | None = Field(default=None, gt=0)
    throughput_rps: float | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def _at_least_one(self) -> PerformanceBudget:
        if all(v is None for v in (self.p50_ms, self.p95_ms, self.p99_ms, self.throughput_rps)):
            raise ValueError(
                "a performance budget needs at least one of p50_ms, p95_ms, p99_ms, throughput_rps"
            )
        return self


class Spec(_Model):
    """A feature specification: the source of truth for docs and tests."""

    spec_version: Literal[1] = 1
    feature: FeatureSlug
    title: str
    summary: str = Field(description="Markdown.")
    owner: str | None = None
    status: Literal["draft", "review", "approved", "deprecated"] = "draft"
    requirements: dict[RequirementId, Requirement] = Field(default_factory=dict)
    contracts: dict[Name, Contract] = Field(default_factory=dict)
    rules: dict[RuleId, BusinessRule] = Field(default_factory=dict)
    states: dict[Name, StateMachine] = Field(default_factory=dict)
    errors: dict[ErrorId, ErrorDef] = Field(default_factory=dict)
    security: Security = Field(default_factory=Security)
    performance: dict[Name, PerformanceBudget] = Field(
        default_factory=dict, description="Contract name -> budget."
    )

    @model_validator(mode="after")
    def _check_references(self) -> Spec:
        problems: list[str] = []

        def check_error(where: str, error_id: str) -> None:
            if error_id not in self.errors:
                problems.append(f"{where} refers to undefined error {error_id}")

        def check_contract(where: str, name: str) -> None:
            if name not in self.contracts:
                problems.append(f"{where} refers to undefined contract '{name}'")

        for rid, req in self.requirements.items():
            if req.contract:
                check_contract(f"requirements.{rid}.contract", req.contract)
            for error_id in req.errors:
                check_error(f"requirements.{rid}.errors", error_id)
            for rule_id in req.rules:
                if rule_id not in self.rules:
                    problems.append(f"requirements.{rid}.rules refers to undefined rule {rule_id}")
            for state in req.states:
                if state not in self.states:
                    problems.append(
                        f"requirements.{rid}.states refers to undefined state machine '{state}'"
                    )
        for name, contract in self.contracts.items():
            for error_id in contract.raises:
                check_error(f"contracts.{name}.raises", error_id)
            if isinstance(contract, HttpContract):
                problems += self._status_problems(name, contract)
        for rid, rule in self.rules.items():
            for i, row in enumerate(rule.decision_table, start=1):
                if row.get("error") is not None:
                    check_error(f"rules.{rid}.decision_table row {i}", str(row["error"]))
        for role, allowed in self.security.authz.items():
            for name in allowed:
                check_contract(f"security.authz.{role}", name)
        if self.security.denied_error:
            check_error("security.denied_error", self.security.denied_error)
        for name in self.performance:
            check_contract("performance", name)

        if problems:
            raise ValueError("invalid references:\n  - " + "\n  - ".join(problems))
        return self

    def role_contracts(self) -> list[str]:
        """The contracts whose callers have roles: those that `authz` must allow or deny.

        Messages, files and commands have no caller with a role, unless `authz` names them.
        """
        if not self.security.authz:
            return []
        named = {name for allowed in self.security.authz.values() for name in allowed}
        return [
            name
            for name, contract in self.contracts.items()
            if name in named or contract.kind not in ("cli", "event", "file")
        ]

    def _status_problems(self, name: str, contract: HttpContract) -> list[str]:
        """An error that has an HTTP status belongs to the outcome with this status."""
        return [
            f"contracts.{name}.outcomes.{status} has {error_id}, whose http_status is {expected}"
            for status, outcome in contract.outcomes.items()
            for error_id in outcome.errors
            if error_id in self.errors
            and (expected := self.errors[error_id].http_status) not in (None, status)
        ]
