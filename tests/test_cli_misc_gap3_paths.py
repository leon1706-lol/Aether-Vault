"""One-liners: daemon stop on POSIX, context diff replay, aero --commit text, inspect attrs, repro with unreadable
arrays, restore failures, watch pattern filtering, replay-actions download."""
import json
import struct
import types

import pytest
from click.testing import CliRunner

from python.av_engine import casobj
from python.av_engine import daemon_client
from python.av_areas.system.service import daemon as cmd_daemon
from python.av_cli.main import cli
from av_engine import remote

pytestmark = pytest.mark.usefixtures("export_signing_key")


def av(*args):
    return CliRunner().invoke(cli, list(args))


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    monkeypatch.setattr("python.av_engine.client.VaultClient.server_available", lambda self: False)
    assert av("init", "--mode", "local", "--yes", "--no-repl").exit_code == 0
    return tmp_path


def test_daemon_stop_signals_the_pid_with_sigterm_off_windows(repo, monkeypatch):
    killed = []
    monkeypatch.setattr(daemon_client, "read_status", lambda *a, **k: {"pid": 4242})
    monkeypatch.setattr(cmd_daemon.os, "kill", lambda pid, sig: killed.append((pid, sig)))
    monkeypatch.setattr(cmd_daemon, "sys", types.SimpleNamespace(platform="linux"))
    result = av("--output", "json", "daemon", "stop")
    assert result.exit_code == 0, result.output
    assert killed == [(4242, 15)]
    assert json.loads(result.output)["data"]["stopped"] is True


def test_context_diff_reports_a_changed_replay_recipe(repo):
    (repo / "a.txt").write_text("1")
    av("add", "a.txt")
    assert av("commit", "-m", "first", "--no-upload").exit_code == 0
    assert av("handoff").exit_code == 0
    baseline = json.loads((repo / "handoff.avh").read_text(encoding="utf-8"))
    baseline["replay"] = {"command": "python something_else.py"}
    other = repo / "old.avh"
    other.write_text(json.dumps(baseline), encoding="utf-8")
    out = av("context", "diff", "--against", str(other)).output
    assert "~ replay recipe changed" in out


def test_aero_sim_commit_prints_the_short_hash_then_reports_no_change(repo):
    from test_aero import make_openfoam

    make_openfoam(repo)
    first = av("aero", "sim", "wing", "--commit")
    assert first.exit_code == 0, first.output
    assert "Committed " in first.output and "(nothing changed)" not in first.output
    tip = (repo / ".av" / "refs" / "heads" / "main").read_text().strip()
    assert f"Committed {tip[:7]}" in first.output
    second = av("aero", "sim", "wing", "--commit")
    assert second.exit_code == 0 and "Committed (nothing changed)" in second.output


def _safetensors(path, metadata):
    header = {"w": {"dtype": "F32", "shape": [1], "data_offsets": [0, 4]}, "__metadata__": metadata}
    head = json.dumps(header).encode()
    path.write_bytes(struct.pack("<Q", len(head)) + head + bytes(4))


def test_inspect_text_lists_the_file_attributes(repo):
    pytest.importorskip("numpy")
    _safetensors(repo / "m.safetensors", {"framework": "test"})
    out = av("inspect", "m.safetensors").output
    assert "  framework: test" in out and "w" in out


def test_repro_compare_ignores_arrays_it_cannot_read(tmp_path):
    from python.av_areas.runs.service import repro as repro_service

    pytest.importorskip("numpy")
    for name in ("a.safetensors", "b.safetensors"):
        head = json.dumps({"q": {"dtype": "F8_E4M3", "shape": [2], "data_offsets": [0, 2]}}).encode()
        (tmp_path / name).write_bytes(struct.pack("<Q", len(head)) + head + b"\x00\x01")
    result = repro_service._compare_file(str(tmp_path / "a.safetensors"), str(tmp_path / "b.safetensors"), 1e-5, 1e-8)
    assert result == {"ok": True, "max_abs": 0.0}


class Resp:
    def __init__(self, status, body=None):
        self.status_code, self._body = status, body or {}

    def json(self):
        return self._body


def test_registry_restore_counts_rejected_object_uploads_as_failed(repo, monkeypatch):
    import hashlib

    body = b"shard-bytes"
    h = hashlib.sha256(body).hexdigest()
    archive = repo / "arc"
    shard = archive / "objects" / h[:2] / h[2:]
    shard.parent.mkdir(parents=True)
    shard.write_bytes(body)
    (archive / "manifest.json").write_text(json.dumps({"objects": [{"hash": h}], "commits": [], "refs": {}}))
    client = types.SimpleNamespace(
        server_url="http://reg", server_available=lambda: True,
        session=types.SimpleNamespace(post=lambda url, data=None, json=None, timeout=None: (data and data.read(), Resp(500))[1]))
    monkeypatch.setattr(remote, "registry", lambda root: client)
    result = av("--output", "json", "registry", "restore", str(archive), "--allow-unsigned")
    data = json.loads(result.output)["data"]
    assert data["failed"] == 1 and data["objects_uploaded"] == 0
    text = av("registry", "restore", str(archive), "--allow-unsigned")
    assert text.exit_code == 15 and "Restore INCOMPLETE" in text.output


def test_watch_ignores_files_outside_the_glob(repo, monkeypatch):
    from python.av_areas.system.service import watch as cmd_watch

    monkeypatch.setattr(cmd_watch, "_try_start_watchdog", lambda repo_root, pattern: None)
    runs = repo / "runs"
    runs.mkdir()
    (runs / "auto.ckpt").write_bytes(b"checkpoint")
    (runs / "notes.txt").write_text("not a checkpoint")
    result = av("watch", "--glob", "runs/*.ckpt", "--interval", "0.1", "--debounce", "0.1", "--max-commits", "1")
    assert result.exit_code == 0, result.output
    tip = (repo / ".av" / "refs" / "heads" / "main").read_text().strip()
    tree = json.loads((repo / ".av" / "commits" / f"{tip}.json").read_text())["tree"]
    assert "runs/auto.ckpt" in tree and "runs/notes.txt" not in tree


def test_replay_actions_downloads_a_log_object_it_does_not_hold(repo, monkeypatch):

    object_id = casobj.write_object(repo, {"kind": "action_log", "actions": [{"action": "proposed"}]})
    path = casobj.object_path(repo, object_id)
    payload = path.read_bytes()
    path.unlink()

    def download(oid, dest):
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(payload)
        return True

    client = types.SimpleNamespace(
        server_url="http://reg", server_available=lambda: True, download_object=download,
        session=types.SimpleNamespace(get=lambda url, **kw: Resp(200, {"id": "log-1", "object_id": object_id})))
    monkeypatch.setattr(remote, "registry", lambda root: client)
    result = av("--output", "json", "replay-actions", "log-1")
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["data"]["actions"] and path.exists()
