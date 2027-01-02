"""Gaps: unstage outside the repo, ambiguous hashes in checkout/restore, metrics tenant lines, script helpers."""
import importlib.util
import json
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner

from python.av_engine import worktree
from python.av_engine.exceptions import AmbiguousCommitHash
from python.av_cli.main import cli
from python.av_server import metrics

ROOT = Path(__file__).resolve().parent.parent


def _load(name):
    spec = importlib.util.spec_from_file_location(f"gap2_{name}", ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    monkeypatch.setattr("python.av_engine.client.VaultClient.server_available", lambda self: False)
    assert CliRunner().invoke(cli, ["init", "--mode", "local", "--yes", "--no-repl"]).exit_code == 0
    return tmp_path


def test_unstage_ignores_paths_outside_the_repo(repo, tmp_path_factory):
    (repo / "a.txt").write_text("a")
    assert CliRunner().invoke(cli, ["add", "a.txt"]).exit_code == 0
    outside = tmp_path_factory.mktemp("outside") / "x.txt"
    outside.write_text("x")
    result = CliRunner().invoke(cli, ["--output", "json", "unstage", str(outside)])
    assert result.exit_code == 0
    assert json.loads(result.output)["data"]["unstaged"] == []


@pytest.mark.parametrize("args", [["checkout", "deadbeef1"], ["restore", "--source", "deadbeef1", "a.txt"]])
def test_ambiguous_hash_prefix_is_a_validation_error(repo, monkeypatch, args):
    def ambiguous(*_a, **_k):
        raise AmbiguousCommitHash("prefix matches several commits")

    monkeypatch.setattr(worktree, "find_commit_file", ambiguous)
    result = CliRunner().invoke(cli, ["--output", "json", *args])
    assert result.exit_code == 15
    assert "several commits" in json.loads(result.output)["error"]["message"]


def test_prometheus_text_reports_per_tenant_requests():
    metrics.reset()
    metrics.record_request("GET", "/x", 200, 0.01, "tenant-a")
    assert 'av_requests_by_tenant_total{tenant_id="tenant-a"} 1' in metrics.render_prometheus_text()
    metrics.reset()


def test_test_badge_rejects_a_junit_file_without_suites(tmp_path):
    xml = tmp_path / "r.xml"
    xml.write_text("<testsuites></testsuites>")
    with pytest.raises(ValueError, match="no <testsuite>"):
        _load("test_badge").counts(xml)


def test_run_tests_lowmem_reset_discards_saved_state(tmp_path, monkeypatch):
    mod = _load("run_tests_lowmem")
    state = tmp_path / "state.json"
    state.write_text("{}")

    class Summary:
        ok = True

    monkeypatch.setattr(mod.lowmem_tests, "run_lowmem", lambda *_a, **_k: Summary())
    assert mod.main(["--reset", "--state", str(state)]) == 0
    assert not state.exists()
