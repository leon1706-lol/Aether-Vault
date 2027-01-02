# ruff: noqa: F811
"""upload scan with a corrupt env snapshot, scoped commits of missing paths, doctor --fix previews and summaries,
staging pool release and unstage of layered entries, devtools and machine helpers."""
import json
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_doctor_flows import Remote, av, make_artifact, messages, repo, report  # noqa: E402,F401,F811

from python.av_engine import machine  # noqa: E402
from python.av_areas.system.service import doctor as doctor_service  # noqa: E402
from python.av_cli import cmd_devtools  # noqa: E402
from python.av_cli import main as main_module  # noqa: E402


def test_corrupt_env_snapshot_does_not_block_the_upload_scan(repo):
    from python.av_cli import core

    (repo / ".av" / "env_snapshot.json").write_text("{ not json", encoding="utf-8")

    class Client:
        def batch_check_objects(self, hashes):  # pragma: no cover - never reached, no candidates
            raise AssertionError("no candidates expected")

    assert core.upload_commit_objects(repo, Client(), {}) is True


def test_scoped_commit_skips_paths_that_do_not_exist(repo):
    from python.av_cli import core

    assert core.commit_scoped_paths(repo, ["never-written.ckpt"], "ckpt") is None
    (repo / "m.bin.av-pointer").write_text("pointer")
    assert core.commit_scoped_paths(repo, ["m.bin.av-pointer"], "ptr") is None
    assert json.loads(av("--output", "json", "log", "--all").output)["data"]["commits"] == []


def _drop_object(repo, entry):
    obj = repo / ".av" / "objects" / entry["hash"][:2] / entry["hash"][2:]
    payload = obj.read_bytes()
    obj.unlink()
    return obj, payload


def _without_chunks(repo, name="m.bin"):
    path = repo / ".av" / "index"
    data = json.loads(path.read_text())
    entries = data.get("entries", data)
    entries[name].pop("chunks", None)
    path.write_text(json.dumps(data))
    return entries[name]


def test_doctor_previews_relinking_a_whole_file_orphan_from_the_remote(repo):
    entry = make_artifact(repo)
    entry = _without_chunks(repo)
    obj, payload = _drop_object(repo, entry)
    Remote.up, Remote.objects = True, {entry["hash"]: payload}
    preview = av("doctor", "--fix", "--dry-run")
    assert "Would re-link m.bin" in preview.output and not obj.exists()
    assert Remote.downloads == []


def test_doctor_relinks_a_stale_pointer_whose_object_only_the_remote_has(repo):
    entry = make_artifact(repo)
    av("rm", "--cached", "m.bin")
    av("commit", "-m", "drop", "--no-upload")
    obj, payload = _drop_object(repo, entry)
    Remote.up, Remote.objects = True, {entry["hash"]: payload}
    preview = av("doctor", "--fix", "--dry-run")
    assert "Would re-link m.bin.av-pointer back into the index" in preview.output and not obj.exists()
    healed = av("doctor", "--fix")
    assert "Re-linked m.bin.av-pointer back into the index" in healed.output
    assert obj.read_bytes() == payload and Remote.downloads == [entry["hash"]]
    assert "m.bin" in json.loads((repo / ".av" / "index").read_text()).get("entries", {})


def _quiet_environment(monkeypatch):
    from python.av_areas.system.service import edition as cmd_edition
    from python.av_areas.system.service import launcher_check

    # An editable checkout can carry two packages installed at different commits.
    monkeypatch.setattr(cmd_edition, "package_versions", lambda: {"aether-vault-lite": "1.0.0", "aether-vault": "1.0.0"})
    monkeypatch.setattr(launcher_check, "foreign_launchers", lambda: [])
    monkeypatch.setattr(launcher_check, "stale_native_launcher", lambda version: None)
    monkeypatch.setattr(doctor_service, "_get_aether_core", lambda: types.SimpleNamespace())
    Remote.up = True


def test_doctor_summary_when_everything_is_healthy(repo, monkeypatch):
    _quiet_environment(monkeypatch)
    out = av("doctor").output
    assert "Everything looks good." in out


def test_doctor_summary_with_fixes_and_no_warnings_left(repo, monkeypatch):
    _quiet_environment(monkeypatch)
    (repo / ".av" / "x.tmp.1").write_text("junk")
    out = av("doctor", "--fix").output
    assert "1 issue(s) fixed, 0 warnings remain, 0 errors." in out
    assert not (repo / ".av" / "x.tmp.1").exists()
    (repo / ".av" / "x.tmp.1").write_text("junk")
    assert "1 issue(s) would be fixed, 0 warnings remain" in av("doctor", "--fix", "--dry-run").output


def test_multi_file_add_releases_the_native_pool_under_the_daemon(repo, monkeypatch):
    from av_areas.vault.service import staging

    released = []
    monkeypatch.setattr(staging, "release_native_pool", lambda: released.append(1))
    monkeypatch.setenv("AV_DAEMON_SERVING", "1")
    monkeypatch.setenv("AV_THREADS", "2")
    (repo / "a.txt").write_text("a")
    (repo / "b.txt").write_text("b")
    assert av("add", "a.txt", "b.txt").exit_code == 0
    assert released == [1]
    released.clear()
    monkeypatch.delenv("AV_DAEMON_SERVING")
    (repo / "a.txt").write_text("a2")
    (repo / "b.txt").write_text("b2")
    assert av("add", "a.txt", "b.txt").exit_code == 0
    assert released == []


def test_unstage_restores_the_committed_layers_into_the_index(repo):
    (repo / "m.bin").write_bytes(b"v1")
    assert av("add", "m.bin").exit_code == 0
    assert av("commit", "-m", "one", "--no-upload").exit_code == 0
    tip = (repo / ".av" / "refs" / "heads" / "main").read_text().strip()
    commit_file = repo / ".av" / "commits" / f"{tip}.json"
    commit = json.loads(commit_file.read_text())
    layers = [{"name": "l0", "hash": "ab" * 32, "size": 2}]
    commit["tree"]["m.bin"]["layers"] = layers
    commit_file.write_text(json.dumps(commit))
    (repo / "m.bin").write_bytes(b"v2-longer")
    assert av("add", "m.bin").exit_code == 0
    assert av("unstage", "m.bin").exit_code == 0
    entry = json.loads((repo / ".av" / "index").read_text()).get("entries", {})["m.bin"]
    assert entry["layers"] == layers and entry["staged"] is False and entry["mtime_ns"] == 0


def test_readme_sync_refreshes_the_docs_facts(tmp_path, monkeypatch):
    monkeypatch.setattr(main_module, "_find_source_root", lambda: tmp_path)
    (tmp_path / "README.md").write_text("5 tests across 1 files\n")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_a.py").write_text("")
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "docs_facts.py").write_text("")
    calls = []
    monkeypatch.setattr(cmd_devtools.subprocess, "run", lambda cmd, **kw: calls.append((cmd, kw["cwd"])))
    cmd_devtools._update_readme_test_badge(3, 0)
    assert calls == [([sys.executable, str(tmp_path / "scripts" / "docs_facts.py"), "--write"], tmp_path)]


def test_lowmem_run_echoes_progress_in_text_mode(tmp_path, monkeypatch, capsys):
    from python.av_areas.system.service import lowmem as lowmem_tests

    summary = types.SimpleNamespace(passed=1, failed=0, errors=0, ok=True)
    monkeypatch.setattr(lowmem_tests, "run_lowmem", lambda *a, **k: (k["echo"]("file a: ok"), summary)[1])
    with pytest.raises(SystemExit) as stop:
        cmd_devtools._run_lowmem_suite(tmp_path, "-k x", 100, False, False, False)
    assert stop.value.code == 0
    out = capsys.readouterr().out
    assert "low-memory mode" in out and "file a: ok" in out


def test_machine_entries_skip_names_that_are_not_files(tmp_path):
    (tmp_path / "real.txt").write_text("x")
    (tmp_path / "adir").mkdir()
    rows, skipped = machine._entries(tmp_path, ["real.txt", "adir", "ghost.txt"], "repo",
                                     include_secrets=False, only=())
    assert [r["path"] for r in rows] == ["real.txt"] and skipped == []


def test_export_logs_progress_every_500_files(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    names = [f"f{i}.txt" for i in range(500)]
    for name in names:
        (root / name).write_text("x")
    answers = {"status": (0, ""), "ls-files": (0, "\0".join(names) + "\0"), "worktree": (0, ""),
               "bundle": (0, ""), "rev-parse": (0, "abc\n")}

    def run(command, cwd=None, timeout=None):
        for key, value in answers.items():
            if key in " ".join(command):
                return value
        return 0, ""

    dest = tmp_path / "usb"
    dest.mkdir()
    logs = []
    out = machine.export_transfer(root, dest, run=run, home=tmp_path / "home", include_claude=False,
                                  log=logs.append)
    assert out["files"] == 500 and "500/500 files" in logs


def test_a_readme_that_already_says_the_measured_ratio_is_left_alone(tmp_path):
    from python.av_areas.system.service import readme_sync

    row = types.SimpleNamespace(operation="re-add unchanged", values={"av": 10.0, "git-lfs": 100.0})
    results = [types.SimpleNamespace(name="noop_status_speed", rows=[row])]
    readme = tmp_path / "README.md"
    readme.write_text("| No-Op | ~2x slower than Git LFS |\n", encoding="utf-8")
    assert readme_sync.sync_perf_ratio(tmp_path, results)
    assert "10x faster than Git LFS" in readme.read_text(encoding="utf-8")
    assert readme_sync.sync_perf_ratio(tmp_path, results) == []

