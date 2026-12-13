# ruff: noqa: F811
"""doctor and gc: summary wording, native-core warning, layered-orphan preview and pointer/compose edge cases."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_doctor_flows import Remote, av, make_artifact, messages, repo, report  # noqa: E402,F401,F811

from python.av_cli import client as client_mod  # noqa: E402
from python.av_cli import cmd_maintenance  # noqa: E402


def test_gc_reports_unreachable_failed_and_successful_runs(repo, monkeypatch):
    Remote.up = False
    assert json.loads(av("--output", "json", "gc").output)["data"]["reason"] == "server_unreachable"
    Remote.up = True
    monkeypatch.setattr(client_mod.VaultClient, "run_gc", lambda self: None)
    assert json.loads(av("--output", "json", "gc").output)["data"]["reason"] == "gc_request_failed"
    assert "GC request failed" in av("gc").output
    monkeypatch.setattr(client_mod.VaultClient, "run_gc", lambda self: {"alive_objects": 3})
    assert json.loads(av("--output", "json", "gc").output)["data"]["ran"] is True


def test_doctor_without_the_native_core_warns(repo, monkeypatch):
    monkeypatch.setattr(cmd_maintenance, "_get_aether_core", lambda: None)
    assert any("not loaded" in m for m in messages(report(av("--output", "json", "doctor"))))


def test_doctor_summary_variants(repo, monkeypatch):
    entry = make_artifact(repo)
    obj = repo / ".av" / "objects" / entry["hash"][:2] / entry["hash"][2:]
    payload = obj.read_bytes()
    obj.unlink()
    Remote.up, Remote.objects = True, {entry["hash"]: payload}
    monkeypatch.setattr(cmd_maintenance, "foreign_launchers", lambda: [], raising=False)
    out = av("doctor", "--fix").output
    assert "issue(s) fixed" in out
    again = av("doctor", "--fix", "--dry-run")
    assert "dry run" in again.output


def test_layered_orphans_check_every_missing_part_remotely(repo):
    from python.av_cli.core import Index

    entry = make_artifact(repo)
    idx = Index(repo)
    layer_hash = "ab" + "0" * 62
    idx.entries["m.bin"]["layers"] = [{"name": "l0", "hash": layer_hash, "size": 3}]
    idx.save()
    Remote.up, Remote.objects = True, {layer_hash: b"abc"}
    preview = av("doctor", "--fix", "--dry-run")
    assert "Would re-link m.bin" in preview.output
    healed = av("doctor", "--fix")
    assert (repo / ".av" / "objects" / layer_hash[:2] / layer_hash[2:]).read_bytes() == b"abc"
    assert healed.exit_code == 0 and entry


def test_stale_pointer_whose_object_exists_is_only_reported_without_fix(repo):
    entry = make_artifact(repo)
    av("rm", "--cached", "m.bin")
    av("commit", "-m", "drop", "--no-upload")
    assert (repo / ".av" / "objects" / entry["hash"][:2] / entry["hash"][2:]).exists()
    assert "stale .av-pointer" in av("doctor").output


def test_unreadable_pointer_file_counts_as_unparseable(repo, monkeypatch):
    (repo / "x.av-pointer").write_text("x")
    original = Path.read_text

    def broken(self, *a, **k):
        if self.name == "x.av-pointer":
            raise OSError("denied")
        return original(self, *a, **k)

    monkeypatch.setattr(Path, "read_text", broken)
    assert "could not parse this pointer file" in av("doctor", "--fix").output


def test_compose_migration_input_errors(repo, tmp_path, monkeypatch):
    pytest.importorskip("yaml")
    odd = tmp_path / "c.yml"
    odd.write_text("services: [a]\n")
    assert "no top-level 'services:'" in av("doctor", "--compose", str(odd)).output
    broken = tmp_path / "b.yml"
    broken.write_text("a: [1\n")
    assert "not valid YAML" in av("doctor", "--compose", str(broken)).output
    monkeypatch.setitem(sys.modules, "yaml", None)
    assert "requires PyYAML" in av("doctor", "--compose", str(odd)).output
    assert cmd_maintenance._compose_env_dict({"environment": ["A=1", "BARE"]}) == {"A": "1"}
