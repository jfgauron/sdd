"""Look up spec items across several spec files."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .context import known_ids
from .contracts import outcome_names
from .loader import SpecError
from .model import Spec

# (feature, kind, name); kind is requirement | outcome | rule | state | performance |
# authorization. The name of an outcome is "<contract>.<outcome>".
CoverageKey = tuple[str, str, str]


@dataclass(frozen=True)
class Ref:
    feature: str
    id: str

    def __str__(self) -> str:
        return f"{self.feature}:{self.id}"


class SpecIndex:
    def __init__(self, specs: list[tuple[Path, Spec]]) -> None:
        self.specs: dict[str, Spec] = {}
        self.paths: dict[str, Path] = {}
        for path, spec in specs:
            if spec.feature in self.specs:
                raise SpecError(path, f"duplicate feature '{spec.feature}'")
            self.specs[spec.feature] = spec
            self.paths[spec.feature] = path

    def resolve(self, ref: str) -> Ref:
        """'FR-001' (when unique across specs) or 'feature:FR-001'."""
        if ":" in ref:
            feature, item = ref.split(":", 1)
            spec = self.specs.get(feature)
            if spec is None or item not in known_ids(spec):
                raise LookupError(f"unknown spec item '{ref}'")
            return Ref(feature, item)
        matches = [f for f, spec in self.specs.items() if ref in known_ids(spec)]
        if not matches:
            raise LookupError(f"unknown spec item '{ref}'")
        if len(matches) > 1:
            raise LookupError(
                f"'{ref}' is ambiguous (in {', '.join(matches)}); write it as 'feature:{ref}'"
            )
        return Ref(matches[0], ref)

    def resolve_kind(self, ref: str, section: str) -> Ref:
        """Resolve and require the item to live in `section` (requirements, rules, ...)."""
        resolved = self.resolve(ref)
        if resolved.id not in getattr(self.specs[resolved.feature], section):
            raise LookupError(f"'{ref}' is not in {section}")
        return resolved

    def coverage_key(self, ref: Ref) -> CoverageKey | None:
        spec = self.specs[ref.feature]
        for kind, section in (
            ("requirement", spec.requirements),
            ("rule", spec.rules),
            ("state", spec.states),
        ):
            if ref.id in section:
                return (ref.feature, kind, ref.id)
        return None

    def coverage_keys(self) -> list[CoverageKey]:
        keys: list[CoverageKey] = []
        for feature, spec in self.specs.items():
            keys += [(feature, "requirement", rid) for rid in spec.requirements]
            keys += [
                (feature, "outcome", f"{name}.{outcome}")
                for name, contract in spec.contracts.items()
                for outcome in outcome_names(contract)
            ]
            keys += [(feature, "rule", rid) for rid in spec.rules]
            keys += [(feature, "state", name) for name in spec.states]
            keys += [(feature, "performance", name) for name in spec.performance]
            keys += [(feature, "authorization", name) for name in spec.role_contracts()]
        return keys

    def label(self, key: CoverageKey) -> str:
        feature, kind, name = key
        spec = self.specs[feature]
        if kind == "requirement":
            return f"{name} {spec.requirements[name].title}"
        if kind == "outcome":
            contract, outcome = name.split(".", 1)
            return f"outcome {outcome} of `{contract}`"
        if kind == "rule":
            return f"{name} {spec.rules[name].title}"
        if kind == "state":
            return f"state machine `{name}`"
        if kind == "authorization":
            return f"authorization for `{name}`"
        return f"performance budget `{name}`"
