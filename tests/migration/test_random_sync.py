"""Random edits and deletions on both sides of a two-way sync, with the source unreachable now and then: no commit of
either side is lost, whatever order they come in."""
from __future__ import annotations

import hashlib
import json
import sys
import tempfile
from pathlib import Path

import pytest
from av_integrations.migration import sync
from av_integrations.migration.state import MigrationError
from av_plugin_sdk.errors import PluginError
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

sys.path.append(str(Path(__file__).parent))
import test_export  # noqa: E402

from .test_sync import av, commit_here, commit_in_git, git, move  # noqa: E402

no_real_registry, pytestmark = test_export.no_real_registry, test_export.pytestmark

NAMES = ["a.txt", "b.txt", "c.txt"]
STEPS = st.lists(st.one_of(
    st.tuples(st.sampled_from(["here", "there"]), st.sampled_from(NAMES)),
    st.tuples(st.just("delete there"), st.sampled_from(NAMES)),
    st.tuples(st.sampled_from(["sync", "sync, offline"]), st.just(""))), min_size=2, max_size=8)


def reachable(root: Path) -> set[tuple[str, str]]:
    """(path, content hash) of every file in every commit a branch of the repository leads to."""
    heads = root / ".av" / "refs" / "heads"
    waiting = [ref.read_text().strip() for ref in heads.rglob("*") if ref.is_file()]
    seen, found = set(), set()
    while waiting:
        identifier = waiting.pop()
        if not identifier or identifier in seen:
            continue
        seen.add(identifier)
        commit = json.loads((root / ".av" / "commits" / f"{identifier}.json").read_text("utf-8"))
        found |= {(path, entry["hash"]) for path, entry in commit["tree"].items()}
        waiting += commit.get("parents") or [commit.get("parent")]
    return found


@settings(max_examples=6, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(STEPS)
def test_no_commit_of_either_side_is_lost(steps):
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as scratch, pytest.MonkeyPatch.context() as patch:
        old, new = Path(scratch) / "old", Path(scratch) / "new"
        old.mkdir()
        new.mkdir()
        git(old, "init", "-q", "-b", "main")
        for key, value in (("user.name", "Bo"), ("user.email", "bo@example.invalid"), ("core.autocrlf", "false")):
            git(old, "config", key, value)
        commit_in_git(old, "start", **{name: name for name in NAMES})
        patch.chdir(new)
        av("init", "--yes", "--no-repl", "--mode", "local")
        identifier = move(str(old), "git", new)
        av("checkout", "main")
        made: set[tuple[str, str]] = set()
        for number, (step, name) in enumerate(steps):
            content = f"{step} {number}\n"
            key = (name, hashlib.sha256(content.encode()).hexdigest())
            if step == "here":
                commit_here(new, f"here {number}", **{name: content})
                made.add(key)
            elif step == "there":
                git(old, "checkout", "-q", "main")
                commit_in_git(old, f"there {number}", **{name: content})
                made.add(key)
            elif step == "delete there":
                if (old / name).exists():
                    commit_in_git(old, f"delete {number}", **{name: None})
            elif step == "sync":
                sync.sync(new, identifier, two_way=True)
            else:
                old.rename(old.with_name("away"))
                before = reachable(new)
                with pytest.raises((MigrationError, PluginError)):
                    sync.sync(new, identifier, two_way=True)
                assert reachable(new) == before
                old.with_name("away").rename(old)
        sync.sync(new, identifier, two_way=True)
        again = sync.sync(new, identifier, two_way=True)
        assert made <= reachable(new)
        assert all(change["decision"] == "open" for change in again["changes"]), again["changes"]
        theirs = {line for line in git(old, "log", "--all", "--format=%s").splitlines() if line.startswith("there ")}
        assert theirs == {f"there {n}" for n, (step, _) in enumerate(steps) if step == "there"}
