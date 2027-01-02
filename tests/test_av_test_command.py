"""`av test` orchestration (selection, workers, repeat, webui, json envelope) with the pytest subprocess faked."""
import io
import json
import subprocess
import types

import pytest
from click.testing import CliRunner

from python.av_engine import perfprofile
from python.av_cli import cmd_devtools, main as main_mod
from python.av_cli.main import cli


class FakeProc:
    def __init__(self, lines, code):
        self.stdout = io.StringIO("".join(lines))
        self.returncode = code

    def wait(self):
        return self.returncode


@pytest.fixture
def source(tmp_path, monkeypatch):
    (tmp_path / "tests").mkdir()
    for name in ("test_a.py", "test_formal_x.py", "test_docs_links.py", "test_properties_p.py"):
        (tmp_path / "tests" / name).write_text("import merge\n")
    (tmp_path / "README.md").write_text("old")
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    monkeypatch.setattr(main_mod, "_find_source_root", lambda: tmp_path)
    monkeypatch.setattr(perfprofile, "profile_value", lambda key, default: 1)
    badges = []
    monkeypatch.setattr(main_mod, "_update_readme_test_badge", lambda passed, failed: badges.append((passed, failed)))
    plan = {"codes": [0], "lines": ["10 passed in 1s\n"]}
    launched = []

    real_popen = subprocess.Popen

    def popen(cmd, *args, **kwargs):
        if not (isinstance(cmd, list) and cmd[1:3] == ["-m", "pytest"]):
            return real_popen(cmd, *args, **kwargs)
        launched.append(cmd)
        code = plan["codes"].pop(0) if len(plan["codes"]) > 1 else plan["codes"][0]
        return FakeProc(plan["lines"], code)

    monkeypatch.setattr(cmd_devtools.subprocess, "Popen", popen)
    return tmp_path, plan, launched, badges


def av(*args):
    return CliRunner().invoke(cli, ["test", *args])


def test_where_and_empty_selection(source):
    root, plan, launched, badges = source
    assert "tests/test_a.py" in av("--where", "merge").output
    assert "no test file mentions 'zzz'" in av("--where", "zzz").output
    as_json = CliRunner().invoke(cli, ["--output", "json", "test", "--where", "merge"])
    assert "tests/test_a.py" in json.loads(as_json.output)["data"]["tests"]
    assert "No tests match that selection." in av("--impacted").output
    empty_json = CliRunner().invoke(cli, ["--output", "json", "test", "--new"])
    assert json.loads(empty_json.output)["data"]["selected"] == [] and launched == []


def test_no_dev_install(tmp_path, monkeypatch):
    monkeypatch.setattr(main_mod, "_find_source_root", lambda: tmp_path)
    assert "requires a development install" in av().output and av().exit_code == 1
    assert CliRunner().invoke(cli, ["--output", "json", "test"]).exit_code == 15


def test_full_run_updates_badge_and_selection_flags(source):
    root, plan, launched, badges = source
    plan["lines"] = ["\x1b[32m10 passed\x1b[0m, 2 failed in 1s\n"]
    result = av("--cov", "--speed", "--slowest", "--junitxml", "out.xml", "-k", "x")
    assert result.exit_code == 0 and "=== Python test suite ===" in result.output
    cmd = launched[-1]
    assert "--cov=python" in cmd and "--durations=20" in cmd and "--durations=25" in cmd and "-k" in cmd and "out.xml" in cmd
    assert badges == []
    plan["lines"] = ["\x1b[32m10 passed\x1b[0m, 2 failed in 1s\n"]
    assert av().exit_code == 0 and badges == [(10, 2)]
    assert av("--formal", "--meta", "--properties").exit_code == 0
    assert sorted(a for a in launched[-1] if a.startswith("tests/")) == ["tests/test_docs_links.py", "tests/test_formal_x.py", "tests/test_properties_p.py"]
    assert badges == [(10, 2)]
    assert av("--light-hypothesis", "tests/test_a.py").exit_code == 0


def test_repeat_stops_at_first_failure(source):
    root, plan, launched, badges = source
    plan["codes"] = [0, 1, 0]
    result = av("--repeat", "3")
    assert result.exit_code == 1 and "--- run 2/3 ---" in result.output and len(launched) == 2


def test_workers_parallel_and_serial_passes(source, monkeypatch):
    root, plan, launched, badges = source
    plan["codes"] = [5, 0]
    assert av("--workers", "2").exit_code == 0
    assert "-n" in launched[0] and "not serial" in launched[0] and "serial" in launched[1]
    plan["codes"] = [1, 0]
    assert av("--workers", "2").exit_code == 1
    plan["codes"] = [0, 2]
    assert av("--workers", "2").exit_code == 2
    monkeypatch.setattr(cmd_devtools.importlib.util, "find_spec", lambda name: None)
    missing = CliRunner().invoke(cli, ["--output", "json", "test", "--workers", "2"])
    assert missing.exit_code == 15 and "pytest-xdist" in missing.output
    assert av("--lowmem", "--workers", "2").exit_code == 2


def test_worker_resolution():
    assert cmd_devtools.resolve_test_workers("3") == 3
    with pytest.raises(Exception, match="not a number"):
        cmd_devtools.resolve_test_workers("many")
    with pytest.raises(Exception, match="1 or more"):
        cmd_devtools.resolve_test_workers("0")
    from python.av_engine import machine

    assert cmd_devtools.resolve_test_workers("auto") >= 1
    import python.av_engine.machine as m

    m_cpu, m_ram = m.cpu_facts, m.total_ram_gb
    m.cpu_facts, m.total_ram_gb = (lambda: {"physical": 8}), (lambda: 16)
    try:
        assert cmd_devtools.resolve_test_workers("auto") == 8
        m.total_ram_gb = lambda: 0
        assert cmd_devtools.resolve_test_workers("AUTO") == 8
    finally:
        m.cpu_facts, m.total_ram_gb = m_cpu, m_ram
    assert machine


def test_webui_branches(source, monkeypatch):
    root, plan, launched, badges = source
    missing = av("--webui")
    assert missing.exit_code == 1 and "requires a development install with the webui/ source" in missing.output
    assert CliRunner().invoke(cli, ["--output", "json", "test", "--webui"]).exit_code == 15
    (root / "webui").mkdir()
    (root / "webui" / "package.json").write_text("{}")
    monkeypatch.setattr(cmd_devtools.shutil, "which", lambda name: None)
    assert "npm not found on PATH" in av("--webui").output
    assert CliRunner().invoke(cli, ["--output", "json", "test", "--webui"]).exit_code == 15
    monkeypatch.setattr(cmd_devtools.shutil, "which", lambda name: "npm")
    runs = []

    def run(cmd, cwd, **kw):
        runs.append((cmd, kw))
        return types.SimpleNamespace(returncode=3 if cmd[1] == "run" else 0)

    monkeypatch.setattr(cmd_devtools.subprocess, "run", run)
    monkeypatch.setattr(cmd_devtools, "_print_synthetic_speed_check", lambda: runs.append("speed"))
    done = av("--webui", "--speed")
    assert done.exit_code == 3 and "=== Web UI test suite" in done.output and "Web UI speed bench" in done.output and "speed" in runs
    as_json = CliRunner().invoke(cli, ["--output", "json", "test", "--webui"])
    envelope = json.loads(as_json.output)["data"]
    assert as_json.exit_code == 0 and envelope["webui_exit_code"] == 0 and envelope["passed"] == 10
    assert runs[-1][1] == {"capture_output": True, "text": True}
    runs.clear()
    monkeypatch.setattr(cmd_devtools.subprocess, "run", lambda cmd, cwd, **kw: types.SimpleNamespace(returncode=4))
    assert av("--webui").exit_code == 4


def test_git_helpers_swallow_failures(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise OSError("no git")

    monkeypatch.setattr(cmd_devtools.subprocess, "run", boom)
    assert cmd_devtools._git_lines(tmp_path, "status") == []
    monkeypatch.setattr(cmd_devtools.subprocess, "run", lambda *a, **k: types.SimpleNamespace(returncode=1, stdout="x\n"))
    assert cmd_devtools._git_lines(tmp_path, "status") == []
    monkeypatch.setattr(cmd_devtools.subprocess, "run", lambda *a, **k: types.SimpleNamespace(returncode=0, stdout="a.py\n\n b.py\n"))
    assert cmd_devtools._changed_files(tmp_path) == [" b.py", "a.py"]


def test_readme_sync_leaves_a_checkout_without_a_readme_alone(tmp_path):
    from av_areas.system.service import readme_sync

    assert readme_sync.update_test_counts(tmp_path, 0, 0) == []
    assert readme_sync.update_test_counts(tmp_path, 3, 1) == []
