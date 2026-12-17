"""Side effects: what sdd saw, and how it differs from what a requirement declares.

A side effect is anything that leaves the program. Only sdd records side effects (session.py):
a test cannot add one, forget one or approve one.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field

from .files import ACTIONS, path_pattern
from .model import SideEffects

FILES_SHOWN = 10
"""How many undeclared files a failure message shows, for each action."""


@dataclass(frozen=True)
class TableChange:
    """What happened to the rows of one table."""

    table: str
    rows: int
    """How many rows more, or less."""
    updated: int = 0
    """How many rows have other values."""

    def __str__(self) -> str:
        parts = [f"{self.rows:+d} rows"] if self.rows or not self.updated else []
        return " and ".join(parts + ([f"{self.updated} updated"] if self.updated else []))


@dataclass
class Effects:
    db: list[TableChange] = field(default_factory=list)
    events: list[str] = field(default_factory=list)
    calls: list[tuple[str, str]] = field(default_factory=list)
    cache_writes: list[str] = field(default_factory=list)
    cache_invalidations: list[str] = field(default_factory=list)
    files: list[tuple[str, str]] = field(default_factory=list)
    """(created | changed | deleted, path)"""
    unexplained: list[str] = field(default_factory=list)
    """What left the program, and that nothing in the wiring explains."""

    def add(self, other: Effects) -> None:
        for name in vars(self):
            getattr(self, name).extend(getattr(other, name))

    def is_empty(self) -> bool:
        return not any(vars(self).values())


def total(several: Iterable[Effects]) -> Effects:
    result = Effects()
    for one in several:
        result.add(one)
    return result


def _key_pattern(key: str) -> re.Pattern[str]:
    """'cart:{customer_id}' matches 'cart:42'."""
    parts = re.split(r"\{[^{}]+\}", key)
    return re.compile(".+?".join(re.escape(part) for part in parts))


def compare(expected: SideEffects, seen: Effects) -> list[str]:
    """The differences, as sentences; empty when everything declared happened, and only that."""
    return [
        *_compare_tables(expected, seen),
        *_compare_events(expected, seen),
        *_compare_calls(expected, seen),
        *_compare_caches(expected, seen),
        *_compare_files(expected, seen),
        *(f"unexplained: {one}" for one in dict.fromkeys(seen.unexplained)),
    ]


def _compare_tables(expected: SideEffects, seen: Effects) -> list[str]:
    problems = []
    found: dict[str, list[TableChange]] = {}
    for change in seen.db:
        found.setdefault(change.table, []).append(change)
    for table, want in expected.db.items():
        changes = found.pop(table, None)
        if changes is None:
            problems.append(f"expected a change to `{table}` ({want}), none seen")
        elif isinstance(want, int):
            rows = sum(change.rows for change in changes)
            updated = sum(change.updated for change in changes)
            if rows != want or updated:
                got = TableChange(table, rows, updated)
                problems.append(f"`{table}`: expected {want:+d} rows, seen {got}")
    for table, changes in found.items():
        problems.append(f"undeclared change to `{table}`: {', '.join(map(str, changes))}")
    return problems


def _compare_events(expected: SideEffects, seen: Effects) -> list[str]:
    problems = []
    emitted = Counter(seen.events)
    for event in expected.expected_events():
        got = emitted.pop(event.name, 0)
        if got == 0:
            problems.append(f"expected event `{event.name}`, not emitted")
        elif event.count != "any" and got != event.count:
            problems.append(f"event `{event.name}`: expected {event.count}, emitted {got}")
    return problems + [f"undeclared event `{name}`{_times(n)}" for name, n in emitted.items()]


def _compare_calls(expected: SideEffects, seen: Effects) -> list[str]:
    problems = []
    made = Counter(seen.calls)
    for call in expected.external_calls:
        got = made.pop((call.service, call.operation), 0)
        name = f"`{call.service}.{call.operation}`"
        if got == 0:
            problems.append(f"expected external call {name}, not made")
        elif call.count != "any" and got != call.count:
            problems.append(f"external call {name}: expected {call.count}, made {got}")
    return problems + [
        f"undeclared external call `{service}.{operation}`{_times(n)}"
        for (service, operation), n in made.items()
    ]


def _times(count: int) -> str:
    return "" if count == 1 else f", {count} times"


def _compare_caches(expected: SideEffects, seen: Effects) -> list[str]:
    problems = []
    for label, declared, keys in (
        ("cache write", expected.cache_set, seen.cache_writes),
        ("cache invalidation", expected.cache_invalidated, seen.cache_invalidations),
    ):
        patterns = [(_key_pattern(key), key) for key in declared]
        for pattern, key in patterns:
            if not any(pattern.fullmatch(got) for got in keys):
                problems.append(f"expected {label} `{key}`, none seen")
        for got in dict.fromkeys(keys):
            if not any(pattern.fullmatch(got) for pattern, _ in patterns):
                problems.append(f"undeclared {label} `{got}`")
    return problems


def _compare_files(expected: SideEffects, seen: Effects) -> list[str]:
    problems = []
    for action, globs in expected.files.globs().items():
        paths = [path for done, path in dict.fromkeys(seen.files) if done == action]
        patterns = [(path_pattern(glob), glob) for glob in globs]
        for pattern, glob in patterns:
            if not any(pattern.fullmatch(path) for path in paths):
                problems.append(f"expected {action} file `{glob}`, none")
        extra = [p for p in paths if not any(pattern.fullmatch(p) for pattern, _ in patterns)]
        problems += [f"undeclared {action} file `{path}`" for path in extra[:FILES_SHOWN]]
        if len(extra) > FILES_SHOWN:
            problems.append(f"and {len(extra) - FILES_SHOWN} more undeclared {action} files")
    return problems


@dataclass(frozen=True)
class Use:
    """One use of a contract in a test, and what it did."""

    contract: str
    """feature:name"""
    failed: bool
    """It was refused, or it ended with an error."""
    effects: Effects


@dataclass(frozen=True)
class Verdict:
    problems: list[str]
    proven: bool
    """The declared effects happened, and only those. A test that only shows that a failure
    does nothing is right, but it does not prove the effects of a success."""


def judge(expected: SideEffects, uses: list[Use]) -> Verdict:
    """Compare a requirement with the uses of its contract in one test.

    A use that succeeds must do what the requirement declares: each of them, or all together.
    A use that fails must do nothing, unless the test shows only failures and the requirement
    says what they do.
    """
    successes = [use.effects for use in uses if not use.failed]
    failures = [use.effects for use in uses if use.failed]
    counted = successes or failures
    if not counted:
        return Verdict([], False)
    problems = compare(expected, total(counted))
    if problems and all(not compare(expected, one) for one in counted):
        problems = []
    if not successes and problems and all(one.is_empty() for one in failures):
        return Verdict([], False)
    if successes:
        for one in failures:
            problems += [f"a use that failed: {p}" for p in compare(SideEffects(), one)]
    return Verdict(problems, not problems)


__all__ = ["ACTIONS", "Effects", "TableChange", "Use", "Verdict", "compare", "judge", "total"]
