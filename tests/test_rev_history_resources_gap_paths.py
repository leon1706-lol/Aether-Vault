"""revert/show/checkout/log edge cases, doctor summary lines, and the resources report's daemon branches."""
import json

import pytest
from click.testing import CliRunner

from python.av_areas.system.service import resources as resources_report
from python.av_cli.main import cli


def av(*args):
    return CliRunner().invoke(cli, list(args))


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    monkeypatch.setattr("python.av_engine.client.VaultClient.server_available", lambda self: False)
    assert av("init", "--mode", "local", "--yes", "--no-repl").exit_code == 0
    return tmp_path


def commit(repo, name, text, message):
    (repo / name).write_text(text)
    assert av("add", name).exit_code == 0
    assert av("commit", "-m", message, "--no-upload").exit_code == 0
    return (repo / ".av" / "refs" / "heads" / "main").read_text().strip()


def test_revert_text_output_and_no_op(repo):
    commit(repo, "a.txt", "1", "first")
    second = commit(repo, "a.txt", "2", "second")
    assert "Reverted" in av("revert", second).output
    assert av("revert", second).exit_code == 11


def test_revert_guards_on_head_and_working_tree(repo):
    first = commit(repo, "a.txt", "1", "first")
    second = commit(repo, "b.txt", "x", "second")
    (repo / ".av" / "HEAD").write_text("ref: refs/heads/empty")
    assert "no commits" in av("revert", first).output
    (repo / ".av" / "HEAD").write_text("ref: refs/heads/main")
    (repo / "a.txt").write_text("dirty")
    assert "uncommitted changes" in av("revert", second).output
    (repo / "a.txt").write_text("1")
    av("add", "a.txt")
    assert "run `av commit`" in av("revert", second, "--no-commit").output


def test_revert_of_a_merge_commit_needs_a_mainline(repo):
    first = commit(repo, "a.txt", "1", "first")
    second = commit(repo, "b.txt", "x", "second")
    path = repo / ".av" / "commits" / f"{second}.json"
    data = json.loads(path.read_text())
    data["parents"] = [first, first]
    path.write_text(json.dumps(data))
    assert "is a merge commit" in av("revert", second).output


def test_show_resolves_missing_tag_files(repo, monkeypatch):
    from python.av_engine import refs

    commit(repo, "a.txt", "1", "first")
    monkeypatch.setattr(refs, "read_tag", lambda root, rev: (_ for _ in ()).throw(refs.TagError("bad tag")))
    assert av("show", "HEAD").exit_code == 0


def test_checkout_edge_cases(repo, monkeypatch):
    first = commit(repo, "a.txt", "1", "first")
    commit(repo, "a.txt", "2", "second")
    (repo / "a.txt").write_text("dirty")
    for index in range(25):
        (repo / f"extra{index}.txt").write_text("x")
        av("add", f"extra{index}.txt")
    out = av("checkout", first).output
    assert "uncommitted changes" in out and "… and" in out
    assert av("checkout", first, "--force").exit_code == 0
    assert "not found" in av("checkout", "0" * 40).output


def test_checkout_downloads_a_commit_the_registry_holds(repo, monkeypatch):
    first = commit(repo, "a.txt", "1", "first")
    data = json.loads((repo / ".av" / "commits" / f"{first}.json").read_text())
    (repo / ".av" / "commits" / f"{first}.json").unlink()
    monkeypatch.setattr("python.av_engine.client.VaultClient.server_available", lambda self: True)
    monkeypatch.setattr("python.av_engine.client.VaultClient.get_commit", lambda self, h: data)
    monkeypatch.setattr("python.av_engine.client.VaultClient.download_object", lambda self, h, p: False)
    av("checkout", first, "--force")
    assert (repo / ".av" / "commits" / f"{first}.json").exists()


def test_restore_reports_ambiguous_and_missing_sources(repo):
    commit(repo, "a.txt", "1", "first")
    assert "not found" in av("restore", "--source", "0" * 40, "a.txt").output


def test_log_all_on_an_empty_repo(repo):
    assert "No commits yet." in av("log", "--all").output
    assert json.loads(av("--output", "json", "log", "--all").output)["data"] == {"commits": []}


def test_doctor_summary_lines(repo):
    (repo / "a.txt").write_text("1")
    av("add", "a.txt")
    av("commit", "-m", "m", "--no-upload")
    assert "warning(s), 0 errors." in av("doctor").output


def test_resources_report_with_a_running_daemon_on_a_small_machine(tmp_path, monkeypatch):
    from python.av_engine import sysres
    from python.av_engine import daemon_client

    snap = {"rss_mb": 50.0, "peak_rss_mb": 60.0, "total_ram_mb": 2048.0, "available_mb": 500.0}
    monkeypatch.setattr(sysres, "snapshot", lambda: snap)
    monkeypatch.setattr(daemon_client, "read_status", lambda root, version: {"running": True, "rss_mb": 20, "peak_rss_mb": 30})
    report = resources_report.build_resources_report(tmp_path)
    assert report["recommended_profile"] == "lowmem" and any("AV_DAEMON_TRIM_SECS" in r for r in report["recommendations"])
    lines = []
    resources_report.render_resources_report(report, lines.append)
    assert any("daemon       : running, 20 MB RSS" in line for line in lines)
    monkeypatch.setattr(daemon_client, "read_status", lambda root, version: (_ for _ in ()).throw(OSError("gone")))
    assert resources_report.build_resources_report(tmp_path)["daemon"]["running"] is False
