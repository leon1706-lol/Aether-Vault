"""Random Git histories with merges, renames, deletions and odd names: every commit arrives with the same files, the same
parents and the same message."""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest
from av_integrations.adapters import SOURCES
from av_integrations.migration import engine, export, report
from av_integrations.migration.plan import options
from av_integrations.migration.state import State
from av_plugin_sdk.types import RunRecord
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from .fake_source import Fake

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")

NAMES = ["a.txt", "b b.txt", "d/e.bin", "d/f/g", "ümlaut.md", "-dash", "x.tar.gz", "UP/low"]
CONTENTS = [b"", b"one\n", b"two\r\ntwo\r\n", bytes(range(256)), b"version 1\n" * 50]
TREES = st.dictionaries(st.sampled_from(NAMES), st.sampled_from(CONTENTS), min_size=1, max_size=5)
# each commit: its tree, and which earlier commits are its parents (none makes a new root)
HISTORIES = st.lists(st.tuples(TREES, st.lists(st.integers(0, 30), max_size=2)), min_size=1, max_size=8)


def stream(history) -> tuple[bytes, list[list[int]]]:
    out, parents_of = [], []
    for number, (tree, wanted) in enumerate(history, 1):
        parents = sorted({1 + p % (number - 1) for p in wanted}) if number > 1 else []
        parents_of.append(parents)
        message = f"commit {number}\n\nbody ü".encode()
        out.append(b"commit refs/heads/b%d\nmark :%d\ncommitter Bo <bo@example.invalid> %d +0130\ndata %d\n%s\n"
                   % (number, number, 1_600_000_000 + number, len(message), message))
        if parents:
            out.append(b"from :%d\n" % parents[0])
            out += [b"merge :%d\n" % p for p in parents[1:]]
        elif number > 1:
            out.append(b"")  # a second root
        out.append(b"deleteall\n")
        for name, content in sorted(tree.items()):
            out.append(b"M 100644 inline %s\ndata %d\n%s\n" % (name.encode(), len(content), content))
    return b"".join(out), parents_of


def git(root: Path, *args: str, data: bytes | None = None) -> str:
    return subprocess.run(["git", "-C", str(root), *args], input=data, capture_output=True, check=True).stdout.decode()


@settings(max_examples=12, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(HISTORIES)
def test_every_commit_of_a_random_history_arrives(history):
    with tempfile.TemporaryDirectory() as scratch:
        source, into = Path(scratch) / "source", Path(scratch) / "into"
        subprocess.run(["git", "init", "-q", str(source)], check=True)
        data, parents_of = stream(history)
        git(source, "fast-import", "--quiet", data=data)
        ids = [git(source, "rev-parse", f"refs/heads/b{n}").strip() for n in range(1, len(history) + 1)]
        plan = engine.make_plan(str(source))
        engine.prepare(into, plan)
        report = engine.run(into, plan["id"])
        assert report["state"] == "finalised", report["open"]
        arrived = State(into, plan["id"]).done_revisions()
        assert set(arrived) == set(ids)
        for number, ((tree, _), parents) in enumerate(zip(history, parents_of), 1):
            commit = json.loads((into / ".av" / "commits" / f"{arrived[ids[number - 1]]}.json").read_text("utf-8"))
            assert {p: e["hash"] for p, e in commit["tree"].items()} == {
                name: hashlib.sha256(content).hexdigest() for name, content in tree.items()}
            wanted = [arrived[ids[p - 1]] for p in parents]
            found = commit.get("parents") or ([commit["parent"]] if commit.get("parent") else [])
            assert found == wanted and commit["message"].rstrip("\n") == f"commit {number}\n\nbody ü"
        export.to_git(into, Path(scratch) / "back")
        trees = lambda root: sorted(git(root, "log", "--exclude=refs/heads/av-imports", "--all", "--format=%T").split())  # noqa: E731
        assert trees(Path(scratch) / "back") == trees(source)


# each run: its experiment, and its parent: none, an earlier run, or one that the source does not list
RUNS = st.lists(st.tuples(st.sampled_from(["a", "b c"]), st.one_of(st.none(), st.integers(0, 30), st.just("gone"))),
                min_size=1, max_size=7)


@settings(max_examples=12, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(RUNS)
def test_random_nested_runs_keep_their_links_and_name_the_broken_ones(made):
    records, broken = [], set()
    for number, (experiment, wanted) in enumerate(made):
        parent = "gone" if wanted == "gone" else f"r{wanted % number}" if wanted is not None and number else ""
        if parent == "gone":
            broken.add(f"r{number}")
        records.append(RunRecord(f"r{number}", experiment=experiment, parent=parent))
    with tempfile.TemporaryDirectory() as scratch, pytest.MonkeyPatch.context() as patch:
        into = Path(scratch) / "into"
        patch.setattr(Fake, "history", [])
        patch.setattr(Fake, "records", records)
        patch.setitem(SOURCES, "fake", Fake)
        planned = engine.make_plan("fake://runs", "fake", options(mode="snapshot"))
        engine.prepare(into, planned)
        assert engine.run(into, planned["id"])["state"] == "finalised"
        kept = report.build(State(into, planned["id"]))["meaning"]
    assert kept["total"] == len(records)
    assert {p["item"] for p in kept["problems"]} == broken
    assert sorted((link["from"], link["to"]) for link in kept["links"]) == sorted(
        (r.id, r.parent) for r in records if r.parent)
