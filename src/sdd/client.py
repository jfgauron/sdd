"""How the Python runtime talks to `sdd test` (session.py). Other languages do the same."""

from __future__ import annotations

import json
import os
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .exchange import Problem, answer
from .loader import discover, load_spec

NO_SESSION = "run the tests with `sdd test`: nobody saw what this test did"


def not_seen() -> str | None:
    """Why side effects cannot be proven in this run, or None."""
    if os.environ.get("SDD_SESSION"):
        return None
    return os.environ.get("SDD_UNSEEN") or NO_SESSION


def ask(request: Mapping[str, Any]) -> dict[str, Any]:
    """Send one request to the session, and wait for its answer."""
    __tracebackhide__ = True  # pytest shows the line of the test
    directory = Path(os.environ["SDD_SESSION"])
    place = _claim(directory)
    try:
        with open(place / "ask", "w", encoding="utf-8") as out:
            out.write(json.dumps(request) + "\n")
        with open(place / "answer", encoding="utf-8") as back:
            found = json.loads(back.readline())
    finally:
        os.unlink(place / "claimed")
    if not found["ok"]:
        raise Problem(found["problem"])
    return found


def _claim(directory: Path) -> Path:
    deadline = time.monotonic() + 600
    while time.monotonic() < deadline:
        for number in range(len(os.listdir(directory))):
            place = directory / str(number)
            try:
                os.close(os.open(place / "claimed", os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            except OSError:
                continue
            return place
        time.sleep(0.01)
    raise Problem("`sdd test` does not answer")


class Talk:
    """What one test says to the session."""

    def __init__(
        self, test: str = "", specs: list[str] | None = None, requirements: list[str] | None = None
    ) -> None:
        self.test, self.specs, self.requirements = test, specs or [], requirements or []
        self.used = False
        self.contracts: set[str] = set()
        """The contracts that it used, as feature:name."""
        self.unchecked: list[str] = []
        """The contracts whose answer nobody checked yet."""
        self.broken: list[str] = []
        """The problems that the guards raised, also when the test caught them."""
        self.denied = False

    def __call__(self, step: str, **asked: Any) -> dict[str, Any]:
        """One request. Without a session, interfaces work, and nobody sees side effects."""
        __tracebackhide__ = True
        if not_seen():
            if step in ("begin", "end"):
                return {"ok": True}
            if step == "service":
                raise Problem(f"a test uses the service `{asked['service']}`: {not_seen()}")
            loaded = [(path, load_spec(path)) for path in discover(map(Path, self.specs))]
            found = answer(
                {spec.feature: (path, spec) for path, spec in loaded}, {"step": step, **asked}
            )
            if not found["ok"]:
                raise Problem(found["problem"])
            return found
        self.used = True
        if "contract" in asked:
            self.contracts.add(asked["contract"])
        common = {"test": self.test, "specs": self.specs, "requirements": self.requirements}
        if step in ("begin", "exchange", "prepare"):
            common["environ"] = dict(os.environ)
        return ask({"do": step, **common, **asked})

    def finish(self) -> dict[str, Any]:
        """The test ended. Gives its problems, and what it proved."""
        nothing: dict[str, Any] = {"problems": [], "proven": [], "unproven": {}}
        if not self.used:
            return nothing
        self.used = False
        return self("finish", denied=self.denied) | {"used": True}
