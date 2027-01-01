"""Both editions on one repository: AV Lite never changes what only AV Main understands, and upgrading needs no
conversion (release-blocking)."""
from __future__ import annotations

import hashlib
import json
import random
import tempfile
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from python.av_engine import editions

#: What every Lite command is allowed to write under `.av/`; anything else there belongs to AV Main.
from .conftest import needs_main

LITE_OWNED = {"objects", "commits", "refs", "logs", "index", "HEAD", "config", "stash", "pending_push", "pending_tags",
              "lock", "queue.lock", "journal", "cache", "statcache", "tmp", "locks", "staging_tmp", "merge_state.json",
              "keys"}


def use(monkeypatch, edition):
    monkeypatch.setenv(editions.ENV_VAR, edition)


def main_metadata(repo) -> dict[str, str]:
    av_dir = repo / ".av"
    return {p.relative_to(repo).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in [*av_dir.rglob("*"), repo / "handoff.avh"]
            if p.is_file() and (p.name == "handoff.avh" or p.relative_to(av_dir).parts[0] not in LITE_OWNED)}


def commit(av, repo, name, text, message):
    (repo / name).write_text(text)
    av("add", name)
    return av.json("commit", "-m", message)["data"]["hash"]


def lite_writes(av, repo):
    """Every Lite command that writes local state."""
    commit(av, repo, "lite.txt", "from lite", "lite commit")
    av("tag", "from-lite")
    av("branch", "lite-branch")
    av("checkout", "lite-branch")
    commit(av, repo, "branch.txt", "x", "on the branch")
    av("checkout", "main")
    assert av.json("merge", "lite-branch", code=16)  # Main's policy holds in Lite too
    av("merge", "lite-branch", "--force")
    (repo / "lite.txt").write_text("dirty")
    av("stash")
    av("stash", "pop")
    av("restore", "--source", "HEAD", "--force", "lite.txt")
    av("revert", "HEAD")
    av("reset", "HEAD~1", "--hard")
    av("tag", "-d", "from-lite")
    av("branch", "-d", "lite-branch")
    av("config", "25")
    av("gc", "--local", "--grace", "0d")
    assert av.json("fsck")["ok"]


@pytest.fixture
def main_repo(tmp_path, monkeypatch, av):
    """A repository with what only AV Main writes: a run, context notes, a policy, signing keys, a handoff."""
    use(monkeypatch, "main")
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    repo = tmp_path / "project"
    repo.mkdir()
    monkeypatch.chdir(repo)
    av("init", "--yes")
    config = repo / ".av" / "config"
    config.write_text(json.dumps({**json.loads(config.read_text()), "remote_url": "", "team_setting": {"kept": 1}}))
    av("run", "start", "sweep-1")
    first = commit(av, repo, "train.py", "lr = 1\n", "main commit")
    av("run", "finish")
    av("context", "note", "keep lr at 1e-4")
    av("policy", "set", "main", "val_loss", "<", "--baseline-ref", "HEAD")
    av("handoff", "--update")
    (repo / ".av" / "from_the_future.json").write_text('{"unknown": true}')
    return repo, first


@needs_main
def test_lite_keeps_everything_main_wrote(main_repo, monkeypatch, av):
    repo, first = main_repo
    before = main_metadata(repo)
    assert len(before) >= 4, before
    journal = (repo / ".av" / "actions.jsonl").read_bytes()  # both editions append to the action log
    use(monkeypatch, "lite")
    assert first in [c["hash"] for c in av.json("log")["data"]["commits"]]
    av("show", first)
    lite_writes(av, repo)
    after = main_metadata(repo)
    assert (repo / ".av" / "actions.jsonl").read_bytes().startswith(journal)
    del before[".av/actions.jsonl"], after[".av/actions.jsonl"]
    assert after == before
    assert json.loads((repo / ".av" / "config").read_text())["team_setting"] == {"kept": 1}
    use(monkeypatch, "main")
    assert av.json("run", "list")["ok"] and av.json("context", "show")["ok"] and av.json("policy", "list")["ok"]


@needs_main
def test_compression_turned_on_by_main_stays_readable_in_lite(tmp_path, monkeypatch, av):
    use(monkeypatch, "main")
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    monkeypatch.chdir(tmp_path)
    av("init", "--yes")
    config = tmp_path / ".av" / "config"
    config.write_text(json.dumps({**json.loads(config.read_text()), "remote_url": ""}))
    av("config", "--compression", "on")
    data = b"abcdefgh" * 300_000
    (tmp_path / "w.bin").write_bytes(data)
    av("add", "w.bin")
    av("commit", "-m", "compressed")
    use(monkeypatch, "lite")
    (tmp_path / "w.bin").unlink()
    av("restore", "--source", "HEAD", "w.bin")
    assert (tmp_path / "w.bin").read_bytes() == data and av.json("fsck")["ok"]


@needs_main
def test_upgrading_to_main_converts_nothing(repo, monkeypatch, av):
    """Lite init and large files, then AV Main on the same directory."""
    noise = random.Random(5).randbytes(3 * 1024 * 1024)
    (repo / "w.bin").write_bytes(noise)
    av("config", "1")
    av("add", "w.bin")
    first = av.json("commit", "-m", "weights")["data"]["hash"]
    av("tag", "v1")
    av("branch", "exp")
    state = {p.relative_to(repo).as_posix(): p.read_bytes() for p in (repo / ".av").rglob("*")
             if p.is_file() and not p.name.endswith("lock")}
    config = json.loads((repo / ".av" / "config").read_text())

    use(monkeypatch, "main")
    assert av.json("upgrade", "check")["data"]["writable"] is True
    assert av.json("log")["data"]["commits"][0]["hash"] == first
    av("checkout", "exp")
    av("checkout", "main")
    assert json.loads((repo / ".av" / "config").read_text()) == config
    changed = [name for name, data in state.items() if (repo / name).read_bytes() != data
               and not name.startswith((".av/logs/", ".av/index"))]
    assert changed == []
    commit(av, repo, "more.txt", "more", "made by main")
    use(monkeypatch, "lite")
    assert av.json("log")["data"]["commits"][1]["hash"] == first and av.json("fsck")["ok"]


@settings(max_examples=15, deadline=None)
@given(st.lists(st.tuples(st.sampled_from(["commit", "branch", "stash", "reset", "stage"]),
                          st.binary(min_size=1, max_size=40)), min_size=1, max_size=8))
def test_local_gc_never_removes_anything_reachable(steps):
    from click.testing import CliRunner

    from python.av_cli.main import cli

    with tempfile.TemporaryDirectory() as folder, pytest.MonkeyPatch.context() as patch:
        repo = Path(folder)
        patch.chdir(repo)
        patch.setenv(editions.ENV_VAR, "lite")
        patch.setenv("AV_NO_DAEMON", "1")

        def av(*args):
            return CliRunner().invoke(cli, ["--output", "json", *args])

        assert av("init", "--yes").exit_code == 0
        for number, (step, data) in enumerate(steps):
            (repo / f"f{number % 3}").write_bytes(data)
            av("add", ".")
            if step == "commit":
                av("commit", "-m", str(number))
            elif step == "branch":
                av("commit", "-m", str(number))
                av("branch", f"b{number}")
            elif step == "stash":
                av("stash")
            elif step == "reset":
                av("reset", "HEAD~1")
        assert av("gc", "--local", "--grace", "0d").exit_code == 0
        checked = av("fsck")
        assert checked.exit_code == 0, checked.output
