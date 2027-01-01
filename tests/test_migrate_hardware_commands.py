"""`av migrate export/import/verify` and `av hardware show/verify/profile` rendering and error paths (machine layer faked)."""
import json

import pytest
from click.testing import CliRunner

from python.av_engine import perfprofile
from python.av_engine import machine
from python.av_cli.main import cli


def av(*args):
    return CliRunner().invoke(cli, list(args))


def data(result):
    assert result.exit_code == 0, result.output
    return json.loads(result.output)["data"]


EXPORT = {"dry_run": False, "files": 12, "bytes": 3 << 30, "dest": "/d/av-transfer", "filesystem": "exFAT",
          "by_folder": {"models": {"files": 2, "bytes": 2 << 30}, "data": {"files": 10, "bytes": 1 << 30}},
          "secrets_skipped": [".env"], "warnings": ["big file"], "registry": {"detail": "backup ok"}}


@pytest.fixture
def toplevel(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(machine, "run_capture", lambda cmd, cwd: (0, str(tmp_path) + "\n"))
    return tmp_path


def test_migrate_export_rendering_and_errors(toplevel, monkeypatch):
    seen = {}

    def export(root, dest, **kw):
        seen.update(root=root, dest=dest, **kw)
        kw["log"]("progress line")
        return dict(EXPORT, dry_run=kw["dry_run"])

    monkeypatch.setattr(machine, "export_transfer", export)
    out = av("migrate", "export", "--dest", str(toplevel / "drive"), "--only", "models", "--no-claude", "--include-secrets", "--allow-dirty", "--registry-backup")
    text = out.output
    assert out.exit_code == 0 and "copied 12 files, 3.0 GB to /d/av-transfer (exFAT)" in text
    assert text.index("models") < text.index("data") and "copy by hand (secrets): .env" in text
    assert "warning: big file" in text and "registry: backup ok" in text and "progress line" in text
    assert seen["only"] == ("models",) and seen["include_claude"] is False and seen["include_secrets"] and seen["registry_backup"]
    assert "would copy" in av("migrate", "export", "--dest", str(toplevel / "d"), "--dry-run").output
    as_json = av("--output", "json", "migrate", "export", "--dest", str(toplevel / "d"))
    assert json.loads(as_json.output)["data"]["files"] == 12 and "progress line" not in as_json.output
    monkeypatch.setattr(machine, "export_transfer", lambda *a, **k: (_ for _ in ()).throw(machine.TransferError("tree is dirty")))
    failed = av("migrate", "export", "--dest", str(toplevel / "d"))
    assert failed.exit_code == 15 and "tree is dirty" in failed.output


def test_migrate_export_outside_git(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(machine, "run_capture", lambda cmd, cwd: (128, ""))
    result = av("migrate", "export", "--dest", str(tmp_path / "d"))
    assert result.exit_code == 15 and "not inside a git repository" in result.output
    bare = EXPORT | {"filesystem": None, "registry": None, "secrets_skipped": [], "warnings": []}
    monkeypatch.setattr(machine, "run_capture", lambda cmd, cwd: (0, str(tmp_path)))
    monkeypatch.setattr(machine, "export_transfer", lambda *a, **k: bare)
    assert "(exFAT)" not in av("migrate", "export", "--dest", str(tmp_path / "d")).output


def test_migrate_import_and_verify(tmp_path, monkeypatch):
    source = tmp_path / "src"
    source.mkdir()
    calls = {}

    def import_transfer(src, repo, home=None, yes=False, dry_run=False):
        calls.update(src=src, repo=repo, home=home, yes=yes, dry_run=dry_run)
        return {"dry_run": dry_run, "targets": 9, "conflicts": ["a"], "written": 7, "skipped": 2, "claude_key": "C--proj"}

    monkeypatch.setattr(machine, "import_transfer", import_transfer)
    assert "would write 9 files (1 differ" in av("migrate", "import", "--source", str(source), "--repo", str(tmp_path), "--home", str(tmp_path), "--dry-run").output
    done = av("migrate", "import", "--source", str(source), "--yes")
    assert "wrote 7, left 2 identical files" in done.output and "project key C--proj" in done.output and "av migrate verify" in done.output
    assert calls["yes"] is True and calls["home"] is None
    assert data(av("--output", "json", "migrate", "import", "--source", str(source)))["written"] == 7
    monkeypatch.setattr(machine, "import_transfer", lambda *a, **k: (_ for _ in ()).throw(machine.TransferError("checksum mismatch")))
    assert "checksum mismatch" in av("migrate", "import", "--source", str(source)).output

    manifest = tmp_path / "manifest.json"
    manifest.write_text("{}")
    monkeypatch.setattr(machine, "verify_transfer", lambda m, repo, home=None: {"ok": True, "checked": 5, "missing": [], "different": []})
    assert "5 files checked: all identical" in av("migrate", "verify", "--manifest", str(manifest), "--repo", str(tmp_path), "--home", str(tmp_path)).output
    assert data(av("--output", "json", "migrate", "verify", "--manifest", str(manifest)))["checked"] == 5
    monkeypatch.setattr(machine, "verify_transfer", lambda m, repo, home=None: {"ok": False, "checked": 5, "missing": ["gone"], "different": ["d"]})
    bad = av("migrate", "verify", "--manifest", str(manifest))
    assert bad.exit_code == 15 and "1 missing, 1 different of 5 files (first: gone)" in bad.output
    monkeypatch.setattr(machine, "verify_transfer", lambda m, repo, home=None: (_ for _ in ()).throw(KeyError("files")))
    assert "cannot verify" in av("migrate", "verify", "--manifest", str(manifest)).output


def test_hardware_show_verify_profile(tmp_path, monkeypatch):
    facts = {"cpu": "x"}
    monkeypatch.setattr(machine, "detect_hardware", lambda: facts)
    monkeypatch.setattr(machine, "hardware_class", lambda f: "workstation")
    monkeypatch.setattr(machine, "hardware_hints", lambda f: ["add RAM"])
    monkeypatch.setattr(machine, "render_hardware", lambda f: "HARDWARE REPORT")
    assert "HARDWARE REPORT" in av("hardware", "show").output
    shown = data(av("--output", "json", "hardware", "show"))
    assert shown["class"] == "workstation" and shown["hints"] == ["add RAM"]

    checks = [{"status": "ok", "name": "sha", "detail": "fine"}, {"status": "skip", "name": "cuda", "detail": "none"}]
    monkeypatch.setattr(machine, "verify_hardware", lambda cpu_only, quick: checks)
    monkeypatch.setattr(machine, "hardware_report_path", lambda: tmp_path / "rep" / "verify.json")
    text = av("hardware", "verify", "--quick", "--cpu-only", "--save").output
    assert "ok    sha" in text and "skip  cuda" in text and "saved to" in text
    assert json.loads((tmp_path / "rep" / "verify.json").read_text())["ok"] is True
    assert data(av("--output", "json", "hardware", "verify"))["report"] is None
    monkeypatch.setattr(machine, "verify_hardware", lambda cpu_only, quick: checks + [{"status": "fail", "name": "matmul", "detail": "mismatch"}])
    failed = av("hardware", "verify", "--save")
    assert failed.exit_code == 15 and "1 check(s) failed: matmul: mismatch" in failed.output
    assert json.loads((tmp_path / "rep" / "verify.json").read_text())["ok"] is False

    monkeypatch.setattr(perfprofile, "_config_path", lambda: tmp_path / "profile.json")
    monkeypatch.setattr(perfprofile, "set_profile", lambda name: tmp_path / "profile.json")
    monkeypatch.setattr(perfprofile, "active_profile_name", lambda: "lowmem")
    out = av("hardware", "profile", "--set", "lowmem").output
    assert "profile: lowmem" in out and "[saved]" in out
    monkeypatch.setattr(perfprofile, "active_profile_name", lambda: "default")
    monkeypatch.setitem(perfprofile.PROFILES, "default", {})
    assert "no overrides" in av("hardware", "profile").output
    as_json = data(av("--output", "json", "hardware", "profile"))
    assert as_json["active"] == "default" and as_json["set"] is False
