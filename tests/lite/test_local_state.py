"""Local-only repositories, the format stamp, `av fsck`, `av gc --local`, `av upgrade` and import isolation."""
from __future__ import annotations

import json
import os

import pytest

from python.av_engine import repoformat
from python.av_engine import localgc
from python.av_engine import editions
from python.av_cli.core import load_config, save_config

from .conftest import lite_process, needs_main
from _engine_patch import patch_engine  # noqa: E402


def commit_file(av, repo, name="a.txt", content="a", message="one"):
    (repo / name).write_text(content)
    av("add", name)
    return av.json("commit", "-m", message)["data"]["hash"]


def set_config(repo, **values):
    save_config(repo, {**load_config(repo), **values})


def queued(repo):
    path = repo / ".av" / "pending_push"
    return json.loads(path.read_text()) if path.exists() else []


def test_lite_init_is_local_only(repo):
    config = load_config(repo)
    assert config["format"] == 1 and "remote_url" not in config


def test_lite_init_json_and_main_only_flags(tmp_path, monkeypatch, lite, av):
    monkeypatch.chdir(tmp_path)
    assert av.json("init", "--protected", code=27)["error"]["code"] == "edition_required"
    assert av.json("init", "--mode", "enterprise", code=27)["error"]["code"] == "edition_required"
    assert "av remote add" in av.json("init", "--token", "t", code=15)["error"]["message"]
    steps = av.json("init")["data"]["next_steps"]
    assert any(s.startswith("av add") for s in steps)


def test_commit_without_remote_queues_nothing(repo, av):
    (repo / "a.txt").write_text("a")
    av("add", "a.txt")
    data = av.json("commit", "-m", "one")["data"]
    assert data["queued"] is False and queued(repo) == []


@pytest.mark.parametrize("command", [("push",), ("pull",), ("fetch", "a.txt")])
def test_remote_commands_name_the_next_step(repo, av, command):
    commit_file(av, repo)
    error = av.json(*command, code=15)["error"]
    assert "av remote add origin URL" in error["message"]


@pytest.mark.parametrize("adopt", [("remote", "add", "origin"), ("remote", "set-url", "origin"), ("config", "--remote-url")])
def test_first_remote_queues_the_whole_history(repo, av, adopt):
    first = commit_file(av, repo)
    second = commit_file(av, repo, content="b", message="two")
    av("tag", "create", "best")
    av(*adopt, "http://127.0.0.1:9")
    assert {e["commit_hash"] for e in queued(repo)} == {first, second}
    assert load_config(repo)["remote_url"] == "http://127.0.0.1:9"


@pytest.mark.parametrize("values", [{"format": 2}, {"format": "x"}, {"min_client": "99.0.0"}])
def test_newer_repository_is_read_only(repo, av, values):
    commit_file(av, repo)
    set_config(repo, **values)
    (repo / "b.txt").write_text("b")
    error = av.json("add", "b.txt", code=25)["error"]
    assert error["code"] == "format_unsupported" and "Update av" in error["message"]
    result = av("log")
    assert "Reading still works" in result.stderr
    assert av.json("capabilities")["data"]["repository"]["compatible"] is False


def test_older_minimum_client_is_accepted():
    assert repoformat.problem({"min_client": "1.14.0"}) is None and repoformat.problem({"min_client": "1"}) is None
    assert repoformat.problem({"min_client": "1.14.1"})


def test_features_name_their_edition(repo, av):
    commit_file(av, repo)
    (repo / ".av" / "context").mkdir()
    (repo / ".av" / "context" / "memory.jsonl").write_text("{}\n")
    (repo / ".av" / "something-new").write_text("x")
    (repo / "handoff.avh").write_text("{}")
    by_where = {f["where"]: f["edition"] for f in repoformat.features(repo)}
    assert by_where[".av/commits"] == "lite" and by_where[".av/context"] == "main"
    assert by_where[".av/something-new"] == "unknown" and by_where["handoff.avh"] == "main"
    assert repoformat.features(repo / "nowhere") == []


def object_paths(repo):
    return sorted(p for p in (repo / ".av" / "objects").rglob("*") if p.is_file())


def test_fsck_sound_then_damaged(repo, av):
    commit_file(av, repo)
    assert av.json("fsck")["data"]["sound"]
    assert "sound" in av("fsck").output
    target = object_paths(repo)[0]
    target.write_bytes(b"damaged")
    error = av.json("fsck", code=26)["error"]
    assert error["code"] == "integrity_failed" and error["data"]["corrupt"][0]["kind"] == "object"
    assert av.json("fsck", "--quick")["data"]["sound"]
    assert "object" in av("fsck", code=26).stdout


def test_fsck_missing_and_remote_only(repo, av):
    commit_file(av, repo)
    object_paths(repo)[0].unlink()
    assert av.json("fsck", code=26)["error"]["data"]["missing"]
    set_config(repo, remote_url="http://127.0.0.1:9")
    data = av.json("fsck")["data"]
    assert data["sound"] and data["remote_only"]
    assert "on the remote only" in av("fsck").output


def test_fsck_commits_refs_and_fetched_commits(repo, av):
    head = commit_file(av, repo)
    from python.av_engine import journal

    journal.checkpoint(repo)  # otherwise the journal would repair the damage this test inflicts
    path = repo / ".av" / "commits" / f"{head}.json"
    commit = json.loads(path.read_text())
    path.write_text(json.dumps({**commit, "message": "changed"}))
    assert av.json("fsck", code=26)["error"]["data"]["corrupt"][0]["kind"] == "commit"
    path.write_text(json.dumps({**commit, "message": "changed", "root_tree_hash": "x"}))
    assert av.json("fsck")["data"]["unverified_commits"] == 1
    assert "no original payload" in av("fsck").output
    path.write_text("not json")
    assert av.json("fsck", code=26)["error"]["data"]["corrupt"]
    path.write_text(json.dumps({**commit, "hash": "0" * 64}))
    assert av.json("fsck", code=26)["error"]["data"]["corrupt"]
    path.unlink()
    problems = av.json("fsck", code=26)["error"]["data"]["missing"]
    assert any(item["kind"] == "ref" for item in problems)


def test_fsck_parent_detached_head_and_legacy_tree(repo, av):
    first = commit_file(av, repo)
    second = commit_file(av, repo, content="b", message="two")
    av("checkout", second)
    (repo / ".av" / "commits" / f"{first}.json").unlink()
    data = av.json("fsck", code=26)["error"]["data"]
    assert any(item["id"] == first and item["kind"] == "commit" for item in data["missing"])
    assert data["checked"]["refs"] >= 2
    from python.av_engine.integrity import tree_entries

    legacy = {"code": {"a.py": "1" * 64}, "artifacts": {"m.bin": {"hash": "2" * 64, "size": 1}}}
    assert dict(tree_entries(legacy)) == {"a.py": ["1" * 64], "m.bin": ["2" * 64]}


def test_gc_local_keeps_everything_referenced(repo, av):
    commit_file(av, repo)
    (repo / "junk.bin").write_bytes(os.urandom(64))
    av("add", "junk.bin")
    av("unstage", "junk.bin")
    leftover = object_paths(repo)[0].parent / "aa.tmp123"
    leftover.write_bytes(b"xx")
    before = len(object_paths(repo))
    assert av.json("gc", "--local")["data"]["kept_within_grace"] == 2  # both younger than 14 days
    dry = av.json("gc", "--local", "--grace", "0s", "--dry-run")["data"]
    assert (dry["objects_removed"], dry["temp_files_removed"]) == (1, 1) and len(object_paths(repo)) == before
    assert "Would delete 1" in av("gc", "--local", "--grace", "0s", "--dry-run").output
    assert "Kept" in av("gc", "--local", "--grace", "1d").output
    assert "Deleted 1" in av("gc", "--local", "--grace", "0s").output
    assert len(object_paths(repo)) == before - 2 and av.json("fsck")["data"]["sound"]


def test_gc_local_follows_documents_and_keeps_stashes(repo, av):
    from python.av_engine import casobj

    commit_file(av, repo)
    inner = casobj.write_object(repo, {"kind": "lesson"})
    outer = casobj.write_object(repo, {"refers": inner})
    (repo / ".av" / "improver_policy.json").write_text(json.dumps({"object": outer}))
    (repo / "a.txt").write_text("changed")
    av("stash", "push")
    stashed = json.dumps(sorted(localgc.roots(repo)))
    av("gc", "--local", "--grace", "0s")
    assert casobj.read_object(repo, inner) and casobj.read_object(repo, outer)
    av("stash", "pop")
    assert (repo / "a.txt").read_text() == "changed" and stashed


def test_gc_local_skips_what_vanished_or_cannot_be_decoded(repo, av, monkeypatch):
    commit_file(av, repo)
    from python.av_engine import objstore

    monkeypatch.setattr(objstore, "iter_object", lambda path: (_ for _ in ()).throw(ValueError("damaged")))
    assert localgc.reachable(repo)
    monkeypatch.setattr(localgc, "_MAX_DOCUMENT", 0)
    assert localgc.reachable(repo)
    monkeypatch.setattr(localgc, "_leftovers", lambda root: [root / "gone.tmp"])
    assert localgc.collect(repo, grace_seconds=0)["temp_files_removed"] == 0


@pytest.mark.parametrize("args", [("--local", "--compress"), ("--dry-run",), ("--local", "--grace", "soon")])
def test_gc_argument_errors(repo, av, args):
    assert av.json("gc", *args, code=15)["error"]["code"] == "validation"


@needs_main
def test_upgrade_check_and_apply(repo, av, monkeypatch):
    head = commit_file(av, repo)
    config = load_config(repo)
    config.pop("format")
    save_config(repo, config)
    (repo / ".av" / "policies.json").write_text("{}")
    data = av.json("upgrade", "check")["data"]
    assert data["conversion_needed"] is False and data["writable"] and not data["format_stamped"]
    assert data["needs_main"] and data["objects_present"]
    out = av("upgrade", "check").output
    assert "No repository conversion needed." in out and "Promotion policies" in out
    monkeypatch.delenv(editions.ENV_VAR)
    from python.av_areas.system.service.edition import store_setting

    store_setting("lite")
    before = (repo / ".av" / "commits" / f"{head}.json").read_bytes()
    assert av.json("upgrade", "apply")["data"]["changes"] == ["selected AV Main", "recorded the repository format"]
    assert (repo / ".av" / "commits" / f"{head}.json").read_bytes() == before
    assert load_config(repo)["project_id"] == config["project_id"]
    assert "Nothing to change." in av("upgrade", "apply").output


def test_upgrade_apply_installs_main_first(repo, av, monkeypatch):
    from python.av_areas.system.command import upgrade as cmd_upgrade

    calls = []
    monkeypatch.setattr(editions, "main_installed", lambda: False)
    monkeypatch.setattr(cmd_upgrade, "install_main", lambda yes, command: calls.append((yes, command)))
    out = av("upgrade", "apply", "--yes").output
    assert calls == [(True, "upgrade apply")] and "- installed AV Main" in out


def test_local_cycle_needs_no_server_package_and_no_network(tmp_path):
    repo = tmp_path / "work"
    repo.mkdir()
    (repo / "model.bin").write_bytes(os.urandom(200_000))
    for args in (("init", "--yes"), ("add", "."), ("commit", "-m", "one", "--metric", "loss=0.1"), ("status",),
                 ("log",), ("diff",), ("branch", "exp"), ("checkout", "exp"), ("restore", "--source", "HEAD", "model.bin"),
                 ("fsck",), ("gc", "--local", "--dry-run"), ("stats",), ("edition",), ("upgrade", "check")):
        done = lite_process(repo, *args)
        assert done.returncode == 0, f"av {' '.join(args)}\n{done.stdout}\n{done.stderr}"
    assert lite_process(repo, "sweep", "list").returncode == 27


def test_doctor_names_the_edition_and_a_local_only_repository(repo, av):
    out = av("doctor").output
    assert "Edition: AV Lite" in out and "No remote configured" in out and "format 1 is readable" in out


def test_doctor_reports_broken_and_mismatched_installs(repo, av, monkeypatch):
    from python.av_engine import sysres
    from python.av_engine import perfprofile
    from python.av_areas.system.service import edition as cmd_edition

    monkeypatch.setattr(cmd_edition, "package_versions", lambda: {"aether-vault": "1.14.0", "aether-vault-lite": None})
    assert "--force-reinstall --no-deps aether-vault-lite" in av("doctor").output
    monkeypatch.setattr(cmd_edition, "package_versions",
                        lambda: {"aether-vault": "1.14.0", "aether-vault-lite": "1.14.1"})
    from python.av_engine import editions

    monkeypatch.setattr(editions, "main_installed", lambda: True)
    assert "differ" in av("doctor").output
    monkeypatch.setattr(sysres, "total_ram_mb", lambda: 4096)
    monkeypatch.setattr(perfprofile, "active_profile_name", lambda: "default")
    assert "lowmem" in av("doctor").output


def test_doctor_warns_about_a_newer_repository(repo, av):
    from python.av_cli.core import load_config, save_config

    save_config(repo, {**load_config(repo), "format": 2})
    assert "[WARN]" in av("doctor").output


def test_a_cloud_copy_drains_without_an_origin(repo, av, monkeypatch):
    from python.av_cli import core

    cfg = core.load_config(repo)
    core.save_config(repo, {**cfg, "remotes": {"cloud": {"url": "http://cloud.invalid", "sync": True}}})
    drained = []
    patch_engine(monkeypatch, "flush_pending_push", lambda *a, **k: drained.append(k))
    (repo / "a").write_text("a")
    av("add", "a")
    av("commit", "-m", "one")
    assert drained and [e.get("remote") for e in core.load_pending_push(repo)] == ["cloud"]
    (repo / "a").write_text("b")
    av("add", "a")
    drained.clear()
    av("commit", "-m", "two", "--no-upload")
    assert not drained
