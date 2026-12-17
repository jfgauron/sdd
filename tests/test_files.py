"""Which files changed, and how the paths of a spec match them."""

from __future__ import annotations

import os

import pytest
from pydantic import ValidationError

from sdd.effects import Effects, compare
from sdd.files import changes, path_pattern, snapshot
from sdd.model import SideEffects


def test_created_changed_and_deleted_files(tmp_path):
    for name in ("same", "mode", "changed", "deleted"):
        (tmp_path / name).write_text("1")
    (tmp_path / "old").mkdir()
    (tmp_path / "old" / "f").touch()
    before = snapshot({"": tmp_path})

    (tmp_path / "same").write_text("1")
    os.utime(tmp_path / "same", (1, 1))
    (tmp_path / "mode").chmod(0o700)
    (tmp_path / "changed").write_text("2")
    (tmp_path / "deleted").unlink()
    (tmp_path / "a" / "b").mkdir(parents=True)
    (tmp_path / "a" / "b" / "c").touch()
    (tmp_path / "empty" / "er").mkdir(parents=True)
    (tmp_path / "link").symlink_to("/")
    (tmp_path / "old" / "f").unlink()
    (tmp_path / "old").rmdir()

    assert changes(before, snapshot({"": tmp_path})) == {
        "created": ["a/b/c", "empty/er/", "link"],
        "changed": ["changed", "mode"],
        "deleted": ["deleted", "old/f"],
    }


def test_a_directory_inside_another_one_is_looked_at_once(tmp_path):
    (tmp_path / "project").mkdir()
    roots = {"~/": tmp_path, "": tmp_path / "project"}
    before = snapshot(roots)
    (tmp_path / "project" / "a").touch()
    (tmp_path / "b").touch()
    assert changes(before, snapshot(roots))["created"] == ["a", "~/b"]


@pytest.mark.parametrize(
    ("glob", "path", "matches"),
    [
        ("a.txt", "a.txt", True),
        ("a.txt", "aXtxt", False),
        ("*.csv", "a.csv", True),
        ("*.csv", "d/a.csv", False),
        ("d/**", "d/a/b", True),
        ("d/**", "e/a", False),
        ("**", "a/b", True),
        ("**/a", "a", True),
        ("**/a", "x/y/a", True),
        ("**/a", "xa", False),
        ("r/*-*.csv", "r/1-2.csv", True),
    ],
)
def test_path_patterns(glob, path, matches):
    assert bool(path_pattern(glob).fullmatch(path)) is matches


def test_files_are_compared_with_the_spec():
    expected = SideEffects(files={"created": ["r/{day}.csv", "x"], "changed": ["~/log"]})
    seen = Effects(
        files=[
            ("created", "r/1.csv"),
            ("created", "r/2.csv"),
            ("changed", "~/log"),
            ("deleted", "~/log"),
        ]
    )
    assert compare(expected, seen) == [
        "expected created file `x`, none",
        "undeclared deleted file `~/log`",
    ]
    assert not expected.is_empty()


@pytest.mark.parametrize("path", ["/etc/x", "../x", ""])
def test_refused_paths(path):
    with pytest.raises(ValidationError):
        SideEffects(files={"created": [path]})
