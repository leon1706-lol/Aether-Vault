"""Remaining gap lines in core staging helpers, handoff notes and the av_sdk.repro re-exports."""
import json

import pytest

from python.av_engine import handoff
from python.av_cli import core
from _engine_patch import patch_engine  # noqa: E402


def test_avignored_directories_are_pruned_from_the_walk(tmp_path):
    (tmp_path / ".av").mkdir()
    (tmp_path / ".avignore").write_text("skipme\n")
    (tmp_path / "skipme").mkdir()
    (tmp_path / "skipme" / "a.txt").write_text("x")
    (tmp_path / "keep.txt").write_text("y")
    names = {p.name for p in core.iter_working_files(tmp_path, repo_root=tmp_path)}
    assert "keep.txt" in names and "a.txt" not in names


def test_failed_publish_removes_the_scratch_object(tmp_path, monkeypatch):
    repo = tmp_path
    (repo / ".av" / "objects").mkdir(parents=True)
    src = repo / "big.bin"
    src.write_bytes(b"payload")
    patch_engine(monkeypatch, "_publish_inline", lambda *_: None)
    patch_engine(monkeypatch, "_get_aether_core", lambda: None)

    def boom(*_):
        raise OSError("publish failed")

    patch_engine(monkeypatch, "_replace_or_accept_concurrent_publish", boom)
    with pytest.raises(OSError, match="publish failed"):
        core.hash_and_publish_whole_file(repo, src)
    assert not list((repo / ".av" / "objects").glob(".stage-tmp.*"))


def test_unreadable_context_memory_reads_as_empty(tmp_path):
    mem = tmp_path / ".av" / "context" / "memory.jsonl"
    mem.mkdir(parents=True)  # a directory where the file should be -> OSError on read
    assert handoff._context_notes(tmp_path) == []


def test_handoff_note_lists_changed_layers(tmp_path):
    (tmp_path / "snapshots").mkdir()
    data = {
        "current_branch": "main", "current_commit_hash": "a" * 40, "generated_at": "now",
        "commit_message": "m", "tags": [], "metrics": {}, "model_paths": [], "dataset_lineage": [],
        "agent_instructions": None,
    }
    diff = [{"rel_path": "m.safetensors", "status": "changed", "changed_layers": ["l1", "l2"]}]
    out = handoff.write_handoff_note(tmp_path, data, "s1", diff)
    assert "changed layers: l1, l2" in out.read_text(encoding="utf-8")


def test_sdk_repro_reexports_the_state_helpers():
    from av_sdk import repro  # av_sdk.repro

    assert set(repro.__all__) == {"capture", "precision_facts", "restore", "restore_from_env"}
    assert all(callable(getattr(repro, n)) for n in repro.__all__)
    json.dumps(sorted(repro.__all__))
