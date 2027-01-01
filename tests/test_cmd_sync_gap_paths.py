# ruff: noqa: F811
"""clone/merge/fetch edge paths against the in-memory registry from test_sync."""
import json
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_sync import FakeRemoteClient, _seed_source_repo, fake_registry, invoke  # noqa: E402,F401



def test_clone_refuses_an_unreachable_registry(fake_registry, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(fake_registry["fake"], "server_available", lambda: False)
    result = invoke("clone", "source", "c")
    assert result.exit_code == 15 and "Registry unreachable" in result.output


def test_clone_records_token_and_a_named_remote(fake_registry, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    result = invoke("clone", "source", "named", "--token", "tok", "--remote", "backup")
    assert result.exit_code == 0, result.output
    cfg = json.loads((tmp_path / "named" / ".av" / "config").read_text())
    assert cfg["remote_api_token"] == "tok" and "backup" in cfg["remotes"]


def test_clone_with_a_bad_remote_name_leaves_nothing_behind(fake_registry, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    result = invoke("clone", "source", "bad", "--remote", "bad name!")
    assert result.exit_code == 15 and not (tmp_path / "bad").exists()


def test_clone_of_an_empty_project_keeps_a_pre_existing_target_dir(fake_registry, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for f in (fake_registry["source"] / ".av" / "commits").glob("*.json"):
        f.unlink()
    (tmp_path / "empty").mkdir()
    result = invoke("clone", "source", "empty")
    assert result.exit_code == 15 and "no commits yet" in result.output
    assert (tmp_path / "empty").exists() and not (tmp_path / "empty" / ".av").exists()


def _clone(tmp_path, monkeypatch, name="cl"):
    monkeypatch.chdir(tmp_path)
    assert invoke("clone", "source", name).exit_code == 0
    monkeypatch.chdir(tmp_path / name)
    return tmp_path / name


def test_merge_of_current_tip_and_of_an_ancestor_is_up_to_date(fake_registry, tmp_path, monkeypatch):
    clone = _clone(tmp_path, monkeypatch)
    tip = (clone / ".av" / "refs" / "heads" / "main").read_text().strip()
    assert "Already up to date." in invoke("merge", tip).output
    as_json = json.loads(CliRunner().invoke(__import__("python.av_cli.main", fromlist=["cli"]).cli,
                                            ["--output", "json", "merge", tip]).output)
    assert as_json["data"]["reason"] == "up_to_date"
    parent = json.loads((clone / ".av" / "commits" / f"{tip}.json").read_text())["parents"][0]
    assert "Already up to date." in invoke("merge", parent).output
    from python.av_cli.main import cli

    again = json.loads(CliRunner().invoke(cli, ["--output", "json", "merge", parent]).output)
    assert again["data"]["reason"] == "up_to_date"


def test_merge_fetches_a_commit_only_the_registry_has(fake_registry, tmp_path, monkeypatch):
    clone = _clone(tmp_path, monkeypatch)
    source = fake_registry["source"]
    monkeypatch.chdir(source)
    (source / "extra.txt").write_text("e")
    invoke("add", "extra.txt")
    assert invoke("commit", "-m", "c3").exit_code == 0
    new_tip = (source / ".av" / "refs" / "heads" / "main").read_text().strip()
    monkeypatch.chdir(clone)
    result = invoke("merge", new_tip[:12])
    assert result.exit_code == 0, result.output
    assert (clone / "extra.txt").read_text() == "e"
    assert invoke("merge", "f" * 40).exit_code == 15


def test_merge_conflict_lists_runs_and_truncates_at_twenty(fake_registry, tmp_path, monkeypatch):
    clone = _clone(tmp_path, monkeypatch)
    invoke("branch", "other")
    for i in range(22):
        (clone / f"c{i:02}.txt").write_text("base")
    invoke("add", ".")
    assert invoke("commit", "-m", "base files").exit_code == 0
    invoke("checkout", "other")
    for i in range(22):
        (clone / f"c{i:02}.txt").write_text("theirs")
    invoke("add", ".")
    assert invoke("commit", "-m", "theirs").exit_code == 0
    invoke("checkout", "main")
    for i in range(22):
        (clone / f"c{i:02}.txt").write_text("ours")
    invoke("add", ".")
    assert invoke("commit", "-m", "ours").exit_code == 0
    result = invoke("merge", "other")
    assert result.exit_code == 14 and "and 2 more" in result.output


def test_fetch_reports_nothing_to_fetch_and_unreachable(fake_registry, tmp_path, monkeypatch):
    clone = _clone(tmp_path, monkeypatch)
    nothing = invoke("fetch", "--all")
    assert nothing.exit_code == 0
    monkeypatch.setattr(fake_registry["fake"], "download_object", lambda *a, **k: False)
    monkeypatch.setattr(fake_registry["fake"], "server_available", lambda: False)
    for f in (clone / ".av" / "objects").rglob("*"):
        if f.is_file():
            f.unlink()
    down = invoke("fetch", "--all")
    assert down.exit_code in (13, 15)


def test_remote_target_uses_a_named_remote(repo):
    from python.av_cli import cmd_sync
    from python.av_cli.core import load_config, save_config
    from python.av_engine.remotes import add_remote

    cfg = add_remote(load_config(repo), "backup", "http://backup.example")
    save_config(repo, cfg)
    assert cmd_sync._remote_target(repo, cfg, "backup")[0] == "http://backup.example"
    assert cmd_sync._remote_target(repo, cfg, None)[0].startswith("http")
    assert pytest


def test_clone_checks_out_the_only_remote_branch_and_drops_the_empty_main_ref(fake_registry, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    source, pid, fake = fake_registry["source"], fake_registry["pid"], fake_registry["fake"]
    tip = (source / ".av" / "refs" / "heads" / "main").read_text().strip()
    fake.recorded_refs = {f"{pid}/dev": tip}
    assert invoke("clone", "source", "devclone").exit_code == 0
    heads = tmp_path / "devclone" / ".av" / "refs" / "heads"
    assert (heads / "dev").read_text().strip() == tip and not (heads / "main").exists()


def test_clone_with_a_ref_to_an_unknown_commit_materializes_an_empty_tree(fake_registry, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    pid, fake = fake_registry["pid"], fake_registry["fake"]
    fake.recorded_refs = {f"{pid}/main": "9" * 64}
    result = invoke("clone", "source", "ghost")
    assert result.exit_code == 0, result.output
    assert not (tmp_path / "ghost" / "train.py").exists()


def test_fetch_downloads_removed_objects(fake_registry, tmp_path, monkeypatch):
    clone = _clone(tmp_path, monkeypatch)
    objects = [f for f in (clone / ".av" / "objects").rglob("*") if f.is_file()]
    assert objects
    for f in objects:
        f.unlink()
    out = invoke("fetch", "--all")
    assert out.exit_code == 0 and "Fetched" in out.output


def test_merge_resolving_a_conflict_with_a_deleted_file_removes_it(fake_registry, tmp_path, monkeypatch):
    clone = _clone(tmp_path, monkeypatch)
    invoke("branch", "other")
    invoke("checkout", "other")
    assert invoke("rm", "train.py").exit_code == 0
    assert invoke("commit", "-m", "theirs removes").exit_code == 0
    invoke("checkout", "main")
    (clone / "train.py").write_text("print('ours')")
    invoke("add", "train.py")
    assert invoke("commit", "-m", "ours edits").exit_code == 0
    assert invoke("merge", "other", "--theirs").exit_code == 0
    assert not (clone / "train.py").exists()


def test_merge_conflict_names_the_runs_of_both_tips(fake_registry, tmp_path, monkeypatch):
    clone = _clone(tmp_path, monkeypatch)
    invoke("branch", "other")
    (clone / "x.txt").write_text("base")
    invoke("add", "x.txt")
    assert invoke("commit", "-m", "base").exit_code == 0
    invoke("checkout", "other")
    (clone / "x.txt").write_text("theirs")
    invoke("add", "x.txt")
    monkeypatch.setenv("AV_RUN_ID", "run-theirs-0001")
    assert invoke("commit", "-m", "theirs").exit_code == 0
    invoke("checkout", "main")
    (clone / "x.txt").write_text("ours")
    invoke("add", "x.txt")
    monkeypatch.setenv("AV_RUN_ID", "run-ours-000001")
    assert invoke("commit", "-m", "ours").exit_code == 0
    result = invoke("merge", "other")
    assert result.exit_code == 14 and "belongs to run:run-ours" in result.output and "run:run-thei" in result.output
