"""What happened to the files in some directories: a look before, a look after."""

from __future__ import annotations

import hashlib
import os
import re
import stat
from collections.abc import Mapping
from pathlib import Path

ACTIONS = ("created", "changed", "deleted")

Snapshot = dict[str, str]
"""Path -> the permissions and the content (a digest). The path of a directory ends with "/"."""


def snapshot(roots: Mapping[str, str | Path]) -> Snapshot:
    """The files under each root. `roots` gives the start of their paths: "" or "~/"."""
    seen: Snapshot = {}
    tops = {os.path.realpath(root) for root in roots.values()}
    for prefix, root in roots.items():
        base = os.path.realpath(root)
        for directory, directories, files in os.walk(base):
            links = [d for d in directories if os.path.islink(os.path.join(directory, d))]
            # a root inside another one is looked at once, with its own prefix
            directories[:] = [
                d
                for d in directories
                if d not in links and os.path.join(directory, d) not in tops - {base}
            ]
            start = os.path.relpath(directory, base)
            start = prefix if start == "." else f"{prefix}{start}/".replace(os.sep, "/")
            for name in directories:
                seen[f"{start}{name}/"] = ""
            for name in [*files, *links]:
                try:
                    seen[start + name] = _version(os.path.join(directory, name))
                except FileNotFoundError:
                    continue  # a temporary file that has just gone
    return seen


def _version(path: str) -> str:
    """A file with a new date but the same content has not changed."""
    found = os.lstat(path)
    if stat.S_ISLNK(found.st_mode):
        return f"link {os.readlink(path)}"
    if not stat.S_ISREG(found.st_mode):
        return f"{found.st_mode:o}"
    try:
        with open(path, "rb") as file:
            content = hashlib.file_digest(file, "sha256").hexdigest()
    except PermissionError:
        content = f"{found.st_size} {found.st_mtime_ns}"
    return f"{found.st_mode:o} {content}"


def changes(before: Snapshot, after: Snapshot) -> dict[str, list[str]]:
    """The created, changed and deleted files; a directory only when it has none of them."""

    def only(there: Snapshot, missing: Snapshot) -> list[str]:
        paths = sorted(set(there) - set(missing))
        return [
            path
            for i, path in enumerate(paths)
            if not (path.endswith("/") and i + 1 < len(paths) and paths[i + 1].startswith(path))
        ]

    both = set(before) & set(after)
    return {
        "created": only(after, before),
        "changed": sorted(path for path in both if before[path] != after[path]),
        "deleted": only(before, after),
    }


def path_pattern(glob: str) -> re.Pattern[str]:
    """`*` is a part of a name; `**` is anything, also in directories below."""
    tokens = {"**/": "(?:.*/)?", "**": ".*", "*": "[^/]*"}
    parts = re.split(r"(\*\*/|\*\*|\*)", glob)
    return re.compile("".join(tokens.get(p) or re.escape(p) for p in parts), re.DOTALL)
