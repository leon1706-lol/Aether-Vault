"""handoff.py: best-effort probes, legacy notes, head states, replay ids, weight diffs and the written note."""
import json
import subprocess
import types

import pytest
from click.testing import CliRunner

from python.av_engine import handoff
from python.av_cli.main import cli
from _engine_patch import patch_engine  # noqa: E402


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    assert CliRunner().invoke(cli, ["init", "--mode", "local", "--yes", "--no-repl"]).exit_code == 0
    return tmp_path


def committed(repo, **files):
    for name, data in files.items():
        (repo / name).write_bytes(data)
        assert CliRunner().invoke(cli, ["add", name]).exit_code == 0
    done = CliRunner().invoke(cli, ["--output", "json", "commit", "-m", "m", "--no-upload"])
    assert done.exit_code == 0, done.output
    return json.loads(done.output)["data"]["hash"] if "hash" in json.loads(done.output)["data"] else None


def test_code_pointer_variants(repo, monkeypatch):
    answers = iter(["sha1\n", "git@x:y\n", " M f\n"])
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: types.SimpleNamespace(returncode=0, stdout=next(answers)))
    assert handoff._code_pointer(repo) == {"git_remote": "git@x:y", "git_sha": "sha1", "dirty": True}
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(OSError()))
    assert handoff._code_pointer(repo) is None
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: types.SimpleNamespace(returncode=1, stdout="x"))
    assert handoff._code_pointer(repo) is None


def test_small_readers(repo):
    av = repo / ".av"
    assert handoff._current_improver_id(repo) is None
    (av / "improver").mkdir()
    (av / "improver" / "current").write_text("imp-1\n")
    assert handoff._current_improver_id(repo) == "imp-1"
    (av / "improver" / "current").write_text("  \n")
    assert handoff._current_improver_id(repo) is None
    assert handoff._load_run_state(repo) == {}
    (av / "run.json").write_text("{broken")
    assert handoff._load_run_state(repo) == {}
    (av / "context").mkdir()
    (av / "context" / "memory.jsonl").write_text('{"ts": 1, "note": "a"}\n\nlegacy text\n')
    assert handoff._context_notes(repo) == [{"ts": 1, "note": "a"}, {"ts": None, "note": "legacy text"}]


def test_commit_parent_and_head_states(repo):
    assert handoff._commit_parent(None) is None
    assert handoff._commit_parent({"parent_hash": "p"}) == "p"
    assert handoff._commit_parent({"parents": ["q", "r"]}) == "q"
    assert handoff._commit_parent({"parents": []}) is None
    head = repo / ".av" / "HEAD"
    head.unlink()
    assert handoff.resolve_head(repo) == ("detached", None)
    head.write_text("abc123")
    assert handoff.resolve_head(repo) == ("detached", "abc123")
    head.write_text("ref: other/place")
    assert handoff.resolve_head(repo)[0] == "detached"
    head.write_text("ref: refs/heads/feat")
    assert handoff.resolve_head(repo) == ("feat", None)


def test_metrics_tail_stops_at_missing_commit(repo, monkeypatch):
    commits = {"c2": {"metrics": {"loss": 1}, "message": "two", "tags": ["run:r9"], "parents": ["c1"]},
               "c1": {"metrics": {}, "message": "one", "parent_hash": "gone"}}
    monkeypatch.setattr(handoff, "resolve_head", lambda root: ("main", "c2"))
    monkeypatch.setattr(handoff, "load_commit", lambda root, h: commits.get(h))
    tail = handoff._metrics_history_tail(repo)
    assert tail == [{"hash": "c2", "message": "two", "metrics": {"loss": 1}, "run_id": "r9"}]


def test_build_dict_replay_and_run(repo):
    committed(repo, **{"m.safetensors": b"w" * 40, "d.csv": b"a,b\n", "c.py": b"x=1\n"})
    av = repo / ".av"
    (av / "env_snapshot.json").write_text(json.dumps({"snapshot_version": 2, "pins": {}, "env": {}}))
    data = handoff.build_handoff_dict(repo, "be careful")
    assert data["replay"]["snapshot_id"] and data["model_paths"][0]["rel_path"] == "m.safetensors"
    assert data["dataset_lineage"][0]["rel_path"] == "d.csv" and "c.py" in data["code_files"]
    (av / "env_snapshot.json").write_text("{broken")
    assert handoff.build_handoff_dict(repo, None)["replay"] is None
    (av / "env_snapshot.json").write_text("[1]")
    assert handoff.build_handoff_dict(repo, None)["replay"] == [1]


def test_replay_id_type_error_is_ignored(repo, monkeypatch):

    (repo / ".av" / "env_snapshot.json").write_text("{}")
    patch_engine(monkeypatch, "env_snapshot_id", lambda snap: (_ for _ in ()).throw(TypeError()))
    assert "snapshot_id" not in handoff.build_handoff_dict(repo, None)["replay"]


def test_upgrade_and_validation_problems():
    assert handoff.upgrade_handoff({"avh_version": "2.0"})["avh_version"] == "2.0"
    upgraded = handoff.upgrade_handoff({"avh_version": "1.0"})
    assert upgraded["context_memory"] == {"notes": [], "metrics_history_tail": []}
    problems = handoff._validate_handoff_structural({"context_memory": {"notes": "x"}, "semantic_summary": 3, "lineage": {}})
    assert "missing avh_version" in problems and "context_memory.notes must be a list" in problems
    assert "semantic_summary must be an object or null" in problems and "lineage missing: run_id" in problems


def test_validate_without_jsonschema(monkeypatch):
    import sys

    monkeypatch.setitem(sys.modules, "jsonschema", None)
    assert "missing avh_version" in handoff.validate_handoff({})


def test_diff_model_weights_cases(repo, monkeypatch):
    parent = {"tree": {"w.bin": {"hash": "a", "layers": []}, "l.safetensors": {"hash": "b", "layers": [{"name": "x", "hash": "1"}, {"name": "y", "hash": "2"}]},
                       "same.bin": {"hash": "s"}}}
    monkeypatch.setattr(handoff, "load_commit", lambda root, h: parent if h == "p" else None)
    current = [{"rel_path": "new.bin", "layers": []},
               {"rel_path": "w.bin", "hash": "changed", "layers": []},
               {"rel_path": "same.bin", "hash": "s", "layers": []},
               {"rel_path": "l.safetensors", "hash": "b2", "layers": [{"name": "x", "hash": "1"}, {"name": "y", "hash": "9"}]}]
    out = {r["rel_path"]: r for r in handoff.diff_model_weights(repo, current, "p")}
    assert out["new.bin"]["status"] == "new"
    assert out["w.bin"]["changed_pct"] == 1.0 and out["same.bin"]["changed_pct"] == 0.0
    assert out["l.safetensors"]["changed_layers"] == ["y"]
    assert handoff.diff_model_weights(repo, current, None)[0]["status"] == "new"


def test_generate_handoff_end_to_end(repo):
    committed(repo, **{"m.safetensors": b"w" * 40, "d.csv": b"a\n"})
    avh, note = handoff.generate_handoff(repo, diff_weights=True, agent_instructions="go")
    text = note.read_text(encoding="utf-8")
    assert "## Weight Changes" in text and "## Model Paths" in text and "## Dataset Lineage" in text
    from python.av_engine.exceptions import ValidationError

    with pytest.raises(ValidationError, match="already exists"):
        handoff.generate_handoff(repo)
    again, _ = handoff.generate_handoff(repo, update=True, with_memory=False, diff_weights=True, since="nope")
    doc = json.loads(again.read_text())
    assert doc["agent_instructions"] == "go" and doc["context_memory"]["notes"] == []


def test_generate_rejects_invalid_document(repo, monkeypatch):
    from python.av_engine.exceptions import ValidationError

    monkeypatch.setattr(handoff, "validate_handoff", lambda doc: ["boom"])
    with pytest.raises(ValidationError, match="failed validation"):
        handoff.generate_handoff(repo)


def test_note_with_no_models_and_no_diff(repo):
    avh, note = handoff.generate_handoff(repo, diff_weights=True)
    assert "No model files tracked" in note.read_text(encoding="utf-8")


def test_the_avh_semantic_summary_always_carries_the_dedup_block(repo, monkeypatch):
    from python.av_engine import handoff

    commit = {"hash": "c" * 64, "tree": {"m.pt": {"hash": "n" * 64, "size": 5, "type": "artifact", "layers": [],
                                                  "chunks": [{"hash": "a" * 64, "size": 5}]}}, "parents": []}
    summary = handoff.build_semantic_summary(repo, commit)
    assert summary["chunks"]["status"] == "measured" and summary["chunks"]["new_bytes"] == 5
    assert {"reused", "new", "reused_bytes", "new_bytes", "dedup_efficiency_bytes"} <= set(summary["chunks"])
