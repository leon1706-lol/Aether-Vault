"""Every mutating agent action lands in `.av/actions.jsonl` so `av replay-actions` has the full decision sequence.

The audit walks the real command tree and the SDK class, so a new mutating verb cannot ship unrecorded.
"""
import json
import subprocess
import os
import sys

import click
import pytest
from click.testing import CliRunner

from av_sdk import Repo
from python.av_engine import actionlog
from python.av_cli.main import cli

from _isolated_env import point_at_dead_registry, subprocess_env


def av(*args):
    return CliRunner().invoke(cli, list(args))


def actions(root):
    return actionlog.read_actions(root)


def test_classification_separates_decisions_from_reads():
    assert actionlog.is_mutating(["improver", "register"]) and actionlog.is_mutating(["promote"])
    assert actionlog.is_mutating(["run", "start"]) and actionlog.is_mutating(["incident", "rollback"])
    for words in (["improver", "show"], ["budget", "show"], ["freeze", "status"], ["strategy", "search"], ["status"],
                  ["add"], [], ["unknown", "register"], ["improver", "lineage"]):
        assert not actionlog.is_mutating(words), words


def test_secret_option_values_are_redacted():
    args = ["--token", "s3cret", "--api-key=abc", "--name", "x", "--password", "p"]
    assert actionlog.redact_args(args) == ["--token", "***", "--api-key=***", "--name", "x", "--password", "***"]


def test_every_mutating_cli_leaf_is_recorded_and_every_read_leaf_is_not(repo):
    """Walks the tree: a mutating leaf under an agent group must record; --help never does."""
    seen = []

    def walk(group, words):
        for name in sorted(group.list_commands(None)):
            cmd = group.get_command(None, name)
            if isinstance(cmd, click.Group):
                walk(cmd, words + [name])
            else:
                seen.append(words + [name])

    walk(cli, [])
    mutating = [w for w in seen if actionlog.is_mutating(w)]
    assert len(mutating) >= 40, mutating  # the agent surface is large; a collapse means the walk or the rule broke
    for words in mutating:
        before = len(actions(repo))
        av(*words, "--help")
        assert len(actions(repo)) == before, f"{' '.join(words)} --help must not record"
    for words in (["improver", "register"], ["budget", "set"], ["freeze", "on"], ["incident"],
                  ["review", "approve"], ["blackboard", "post"], ["lessons", "update"]):
        before = len(actions(repo))
        av(*words)  # fails for missing args or an unreachable registry: the attempt is still the decision
        assert len(actions(repo)) == before + 1, words
        assert actions(repo)[-1]["action"] == " ".join(words) and actions(repo)[-1]["command"] is None
    before = len(actions(repo))
    av("improver", "show", "x")
    av("freeze", "status")
    assert len(actions(repo)) == before


def test_the_recorded_entry_has_surface_exit_code_and_redacted_args(repo):
    res = av("improver", "register", "--no-sign", "--token", "hunter2")
    entry = actions(repo)[-1]
    assert entry["action"] == "improver register" and entry["details"]["surface"] == "cli"
    assert entry["details"]["exit_code"] == res.exit_code and "hunter2" not in json.dumps(entry)
    assert entry["details"]["args"][-2:] == ["--token", "***"]


def test_the_log_can_be_switched_off(repo, monkeypatch):
    monkeypatch.setenv("AV_ACTION_LOG", "0")
    av("freeze", "on")
    assert actions(repo) == []


def test_commits_are_recorded_through_the_single_writer(repo):
    (repo / "a.txt").write_text("1", encoding="utf-8")
    assert av("add", "a.txt").exit_code == 0 and av("commit", "-m", "m", "--no-upload").exit_code == 0
    last = actions(repo)[-1]
    assert last["action"] == "commit" and len(last["details"]["args"][0]) == 64


def test_every_mutating_sdk_method_records_and_reads_do_not(repo, unreachable_client):
    names = [n for n in vars(Repo) if not n.startswith("_") and callable(getattr(Repo, n))]
    words_of = {n: [{"tool": "tools"}.get(n.split("_")[0], n.split("_")[0]), *n.split("_")[1:]] for n in names}
    wrapped = [n for n in names if hasattr(getattr(Repo, n), "__wrapped__")]
    assert sorted(wrapped) == sorted(n for n in names if actionlog.is_mutating(words_of[n]))
    assert {"improver_register", "budget_set", "freeze_set", "eval_score", "run_start", "sandbox_run",
            "tool_manifest_set", "context_note"} <= set(wrapped)
    assert not {"status", "improver_show", "freeze_status", "search_runs", "budget_show"} & set(wrapped)
    with Repo(repo) as r:
        with pytest.raises(Exception):
            r.freeze_set(True)  # no registry configured: raises, still recorded with its exit code
    entry = actions(repo)[-1]
    assert entry["action"] == "freeze set" and entry["details"]["surface"] == "sdk" and entry["details"]["exit_code"] != 0


def test_a_non_sdk_failure_is_recorded_as_exit_1(repo, monkeypatch):
    with Repo(repo) as r:
        monkeypatch.setattr("av_engine.remote.registry",
                            lambda root: (_ for _ in ()).throw(RuntimeError("boom")))
        with pytest.raises(RuntimeError):
            r.freeze_set(True)
    assert actions(repo)[-1]["details"]["exit_code"] == 1


def test_recording_never_raises_and_needs_a_repo(tmp_path, monkeypatch):
    actionlog.record(None, ["freeze", "on"], "cli")
    blocked = tmp_path / ".av"
    blocked.write_text("a file, so the log cannot be created", encoding="utf-8")
    actionlog.record(tmp_path, ["freeze", "on"], "cli")  # OSError swallowed


def test_run_finish_publishes_the_log_under_the_run(repo, monkeypatch):
    from python.av_areas.runs.service import runs as run_service

    published = []
    monkeypatch.setattr("python.av_engine.actionlog.publish_action_log",
                        lambda root, client, project, run: published.append((project, run)) or "obj")

    class Client:
        def server_available(self):
            return True

    assert run_service._publish_actions(repo, Client(), "run-9") == "obj" and published[0][1] == "run-9"

    class Offline(Client):
        def server_available(self):
            return False

    assert run_service._publish_actions(repo, Offline(), "run-9") is None

    class Broken(Client):
        def server_available(self):
            raise RuntimeError("boom")

    assert run_service._publish_actions(repo, Broken(), "run-9") is None


def test_the_replay_chain_works_end_to_end_with_a_real_cli_repro(tmp_path):
    env_repo = tmp_path / "scratch"
    env_repo.mkdir()
    av_exe = [sys.executable, "-m", "av_cli.main"]
    root = str(__import__("pathlib").Path(__file__).resolve().parents[1])
    env = subprocess_env(tmp_path / "home", PYTHONPATH=os.path.join(root, "python"))
    run = lambda *a: subprocess.run([*av_exe, *a], cwd=env_repo, env=env, capture_output=True, text=True)  # noqa: E731
    assert run("init", "--mode", "local", "--yes", "--no-repl").returncode == 0
    point_at_dead_registry(env_repo)
    run("run", "start", "r1")
    run("context", "note", "decided to lower lr")
    lines = [json.loads(line) for line in (env_repo / ".av" / "actions.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [line["action"] for line in lines] == ["run start", "context note"]
