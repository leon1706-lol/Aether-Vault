"""`av doctor` repo diagnostics and --fix/--dry-run recovery against a scratch repo with a scripted registry client."""
import json

import pytest
from click.testing import CliRunner

from python.av_cli import client as client_mod
from python.av_cli.main import cli


def av(*args):
    return CliRunner().invoke(cli, list(args))


class Remote:
    up = False
    objects: dict = {}
    downloads: list = []


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    Remote.up, Remote.objects, Remote.downloads = False, {}, []
    monkeypatch.setattr(client_mod.VaultClient, "server_available", lambda self: Remote.up)
    monkeypatch.setattr(client_mod.VaultClient, "object_exists", lambda self, h: h in Remote.objects)

    def download(self, h, dest):
        Remote.downloads.append(h)
        if h not in Remote.objects:
            return False
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(Remote.objects[h])
        return True

    monkeypatch.setattr(client_mod.VaultClient, "download_object", download)
    assert av("init", "--mode", "local", "--yes", "--no-repl").exit_code == 0
    return tmp_path


def report(result):
    assert result.exit_code == 0, result.output
    return json.loads(result.output)["data"]


def messages(data):
    return [c["message"] for c in data["checks"]]


def make_artifact(repo, name="m.bin", payload=b"weights" * 100):
    assert av("config", "0").exit_code == 0
    (repo / name).write_bytes(payload)
    assert av("add", name).exit_code == 0
    entries = json.loads((repo / ".av" / "index").read_text())
    entry = entries.get("entries", entries)[name]
    return entry


def test_healthy_and_pending_reports(repo):
    clean = av("doctor")
    assert clean.exit_code == 0 and "Repository found" in clean.output and "No commits pending push" in clean.output
    assert "unreachable" in clean.output and "warning(s), 0 errors." in clean.output
    (repo / ".av" / "commits" / "x.tmp.123").write_text("junk")
    (repo / "a.txt").write_text("1")
    av("add", "a.txt")
    av("commit", "-m", "m", "--no-upload")
    data = report(av("--output", "json", "doctor"))
    assert any("pending push" in m for m in messages(data)) and any("leftover temp file" in m for m in messages(data))
    assert data["dry_run"] is False and data["speed_probes"] is None


def test_structure_and_resources_and_speed(repo, monkeypatch):
    import shutil

    shutil.rmtree(repo / ".av" / "refs" / "heads")
    assert any("Missing repository structure" in m for m in messages(report(av("--output", "json", "doctor"))))
    from python.av_cli import speedcheck

    monkeypatch.setattr(speedcheck, "run_real_repo_probes", lambda root, lc, iw: [("probe", 1.5)])
    data = report(av("--output", "json", "doctor", "--speed", "--resources"))
    assert data["speed_probes"] == [{"label": "probe", "elapsed_ms": 1.5}] and data["resources"]
    text = av("doctor", "--resources")
    assert text.exit_code == 0


def test_orphaned_artifact_object_recovery(repo):
    entry = make_artifact(repo)
    obj = repo / ".av" / "objects" / entry["hash"][:2] / entry["hash"][2:]
    payload = obj.read_bytes()
    obj.unlink()
    unrecovered = av("doctor")
    assert "pointer entry(ies) missing their object" in unrecovered.output and "m.bin" in unrecovered.output
    stuck = av("doctor", "--fix")
    assert "--fix could not recover" in stuck.output
    Remote.up, Remote.objects = True, {entry["hash"]: payload}
    preview = av("doctor", "--fix", "--dry-run")
    assert "[WOULD FIX]" in preview.output and "Would re-link m.bin" in preview.output and "dry run" in preview.output and not obj.exists()
    healed = av("doctor", "--fix")
    assert "[FIXED]" in healed.output and "Re-linked m.bin" in healed.output and obj.read_bytes() == payload
    assert "No orphaned pointer entries" in av("doctor").output


def test_stale_pointer_files(repo):
    entry = make_artifact(repo)
    h = entry["hash"]
    pointer = repo / "m.bin.av-pointer"
    assert pointer.exists()
    av("rm", "--cached", "m.bin")
    av("commit", "-m", "drop", "--no-upload")
    assert "stale .av-pointer file(s) with no tracked entry" in av("doctor").output
    fixed = av("doctor", "--fix", "--dry-run")
    assert "Would re-link m.bin.av-pointer back into the index" in fixed.output
    real = av("doctor", "--fix")
    assert "Re-linked m.bin.av-pointer back into the index" in real.output
    (repo / "junk.av-pointer").write_text("not a pointer")
    bad = av("doctor", "--fix")
    assert "could not parse this pointer file" in bad.output
    (repo / "junk.av-pointer").unlink()
    obj = repo / ".av" / "objects" / h[:2] / h[2:]
    payload = obj.read_bytes()
    obj.unlink()
    (repo / "gone.av-pointer").write_text(pointer.read_text())
    lost = av("doctor", "--fix")
    assert "could not recover: object missing locally and on the remote" in lost.output
    Remote.up, Remote.objects = True, {h: payload}
    pulled = av("doctor", "--fix")
    assert "Re-linked gone.av-pointer" in pulled.output and obj.exists()
    preview = av("doctor", "--fix", "--dry-run")
    assert preview.exit_code == 0


def test_pending_queue_fix_modes(repo, monkeypatch):
    from python.av_cli import cmd_maintenance

    (repo / "a.txt").write_text("1")
    av("add", "a.txt")
    av("commit", "-m", "m", "--no-upload")
    entries = json.loads((repo / ".av" / "pending_push").read_text())
    ghost = dict(entries[0], commit_hash="0" * 64)
    (repo / ".av" / "pending_push").write_text(json.dumps([*entries, ghost]))
    offline = av("doctor", "--fix", "--dry-run")
    assert "Would clear 1 unrecoverable pending-push entry" in offline.output and "pending push" in offline.output
    Remote.up = True
    reachable = av("doctor", "--fix", "--dry-run")
    assert "Would retry pushing 1 remaining pending commit(s)" in reachable.output
    monkeypatch.setattr(cmd_maintenance, "flush_pending_push", lambda root, client: [])
    done = av("doctor", "--fix")
    assert "Cleared 1 unrecoverable" in done.output and "Retried pending push queue: pushed 1, 0 still pending" in done.output
    monkeypatch.setattr(cmd_maintenance, "flush_pending_push", lambda root, client: list(entries))
    (repo / ".av" / "pending_push").write_text(json.dumps(entries))
    still = av("doctor", "--fix")
    assert "1 commit(s) pending push" in still.output and "[FIXED] Retried" not in still.output
    Remote.up = False
    down = av("doctor", "--fix")
    assert "pending push" in down.output
    (repo / ".av" / "commits" / "y.tmp.1").write_text("j")
    removed = av("doctor", "--fix")
    assert "Removed 1 leftover temp file" in removed.output and "issue(s) fixed" in removed.output
    (repo / ".av" / "commits" / "y.tmp.1").write_text("j")
    assert "Would remove 1 leftover" in av("doctor", "--fix", "--dry-run").output
