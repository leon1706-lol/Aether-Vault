# ruff: noqa: F811
"""pull divergence run ids and merge target edge cases against the in-memory registry."""
import json
import sys
from pathlib import Path

import pytest


sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_sync import fake_registry, invoke  # noqa: E402,F401


def _tip(root):
    return (root / ".av" / "refs" / "heads" / "main").read_text().strip()


def test_pull_divergence_names_the_runs_of_both_tips(fake_registry, tmp_path, monkeypatch):
    source, fake = fake_registry["source"], fake_registry["fake"]
    monkeypatch.chdir(tmp_path)
    assert invoke("clone", "source", "work").exit_code == 0
    work = tmp_path / "work"
    monkeypatch.chdir(source)
    (source / "train.py").write_text("remote")
    invoke("add", "train.py")
    monkeypatch.setenv("AV_RUN_ID", "run-remote-0001")
    assert invoke("commit", "-m", "remote").exit_code == 0
    monkeypatch.chdir(work)
    fake.reject_pushes = True
    (work / "train.py").write_text("local")
    invoke("add", "train.py")
    monkeypatch.setenv("AV_RUN_ID", "run-local-00001")
    assert invoke("commit", "-m", "local").exit_code == 0
    fake.reject_pushes = False
    result = invoke("pull")
    assert result.exit_code == 14, result.output
    assert "belongs to run:run-loca" in result.output
    assert "belongs to run:run-remo" in result.output


def test_merge_of_a_name_that_is_branch_and_tag_is_rejected(fake_registry, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert invoke("clone", "source", "cl").exit_code == 0
    clone = tmp_path / "cl"
    monkeypatch.chdir(clone)
    tip = _tip(clone)
    parent = json.loads((clone / ".av" / "commits" / f"{tip}.json").read_text())["parents"][0]
    (clone / ".av" / "refs" / "heads" / "dup").write_text(tip)
    (clone / ".av" / "refs" / "tags").mkdir(parents=True, exist_ok=True)
    (clone / ".av" / "refs" / "tags" / "dup").write_text(parent)
    result = invoke("merge", "dup")
    assert result.exit_code == 15 and "both a branch and a tag" in result.output
    assert _tip(clone) == tip


def test_merge_fetches_the_missing_commit_behind_a_local_ref(fake_registry, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert invoke("clone", "source", "cl").exit_code == 0
    clone, source = tmp_path / "cl", fake_registry["source"]
    monkeypatch.chdir(source)
    (source / "extra.txt").write_text("e")
    invoke("add", "extra.txt")
    assert invoke("commit", "-m", "c3").exit_code == 0
    new_tip = _tip(source)
    monkeypatch.chdir(clone)
    (clone / ".av" / "refs" / "heads" / "ghost").write_text(new_tip)
    assert not (clone / ".av" / "commits" / f"{new_tip}.json").exists()
    result = invoke("merge", "ghost")
    assert result.exit_code == 0, result.output
    assert (clone / ".av" / "commits" / f"{new_tip}.json").exists()
    assert (clone / "extra.txt").read_text() == "e"


def test_merge_refuses_a_legacy_format_tree(fake_registry, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert invoke("clone", "source", "cl").exit_code == 0
    clone = tmp_path / "cl"
    monkeypatch.chdir(clone)
    tip = _tip(clone)
    legacy = json.loads((clone / ".av" / "commits" / f"{tip}.json").read_text())
    legacy.update(hash="a" * 40, parents=[tip], tree={"code": {}, "artifacts": {}})
    (clone / ".av" / "commits" / f"{'a' * 40}.json").write_text(json.dumps(legacy))
    (clone / ".av" / "refs" / "heads" / "legacy").write_text("a" * 40)
    result = invoke("merge", "legacy", "--no-ff")
    assert result.exit_code == 15 and "legacy-format" in result.output
    assert _tip(clone) == tip


def test_a_failed_clone_keeps_a_folder_that_was_already_there(tmp_path):
    from av_areas.vault.service.cloning import _remove_partial

    for name, made in (("new", True), ("old", False)):
        (tmp_path / name / ".av").mkdir(parents=True)
        _remove_partial(tmp_path / name, made)
    assert not (tmp_path / "new").exists()
    assert (tmp_path / "old").is_dir() and not (tmp_path / "old" / ".av").exists()


def test_the_origin_of_a_repository_without_one_is_refused(tmp_path):
    from av_areas.vault.service.remote_side import remote_target
    from av_engine.exceptions import NoRemoteError

    with pytest.raises(NoRemoteError):
        remote_target(tmp_path, {}, None)
