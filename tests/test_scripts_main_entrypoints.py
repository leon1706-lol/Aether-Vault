"""CLI entry points of append_perf_history, ci_summary and check_deprecations."""
import importlib.util
import json
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def load(name):
    spec = importlib.util.spec_from_file_location(f"cov2_{name}", SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[f"cov2_{name}"] = module
    spec.loader.exec_module(module)
    return module


perf = load("append_perf_history")
ci = load("ci_summary")
dep = load("check_deprecations")


def argv(monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", ["prog", *map(str, args)])


# ---- append_perf_history -----------------------------------------------------

ENTRY = {"date": "2026-12-12", "version": "1.9.1", "os": "x", "python": "3.14", "probes": {"Index.save() (500 entries)": 1.5}}


@pytest.fixture
def perf_paths(tmp_path, monkeypatch):
    monkeypatch.setattr(perf, "PERF_HISTORY_PATH", tmp_path / "history.json")
    monkeypatch.setattr(perf, "BENCHMARKS_PATH", tmp_path / "BENCH.md")
    return tmp_path


def test_perf_main_writes_history_and_trend(perf_paths, monkeypatch, capsys):
    capture = perf_paths / "capture.json"
    capture.write_text(json.dumps(ENTRY))
    board = perf_paths / "board.json"
    board.write_text(json.dumps({"schema": "rss-scoreboard-1.0", "scenarios": {"status_cold": {"peak_rss_mb": 30.0}, "other": {"peak_rss_mb": 1}}}))
    saved = perf_paths / "saved.json"
    argv(monkeypatch, "--from-json", capture, "--from-scoreboard", board, "--save-speedcheck-json", saved)
    assert perf.main() == 0
    out = capsys.readouterr().out
    assert "Peak RSS" in out and "Appended to" in out
    history = json.loads((perf_paths / "history.json").read_text())
    assert history["entries"][0]["rss_mb"] == {"status_cold": 30.0}
    assert json.loads(saved.read_text())["rss_mb"] == {"status_cold": 30.0}
    assert "Index.save()" in (perf_paths / "BENCH.md").read_text()
    assert perf.main() == 0
    assert len(json.loads((perf_paths / "history.json").read_text())["entries"]) == 2


def test_perf_dry_run_touches_nothing(perf_paths, monkeypatch, capsys):
    capture = perf_paths / "capture.json"
    capture.write_text(json.dumps(ENTRY))
    argv(monkeypatch, "--from-json", capture, "--dry-run")
    assert perf.main() == 0
    assert "[DRY RUN]" in capsys.readouterr().out
    assert not (perf_paths / "history.json").exists()


def test_perf_capture_reduces_samples(monkeypatch):
    from av_areas.system.service import speedcheck

    monkeypatch.setattr(speedcheck, "run_synthetic_probes_sampled",
                        lambda a, b, tmp: [("Index.save()", [1.0], 1.234, 5, "x")])
    entry = perf.capture_speedcheck_entry()
    assert entry["probes"] == {"Index.save()": 1.23} and entry["version"]


def test_perf_version_fallback(monkeypatch):
    import builtins

    real = builtins.__import__

    def deny(name, *a, **k):
        if name.startswith("av_core") or name in ("setuptools_scm", "importlib.metadata"):
            raise ImportError(name)
        return real(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", deny)
    assert perf._project_version() == "unknown"


def test_perf_history_schema_and_scoreboard_validation(perf_paths):
    (perf_paths / "history.json").write_text(json.dumps({"schema": "bogus", "entries": []}))
    with pytest.raises(SystemExit):
        perf.load_history()
    bad = perf_paths / "bad.json"
    bad.write_text(json.dumps({"schema": "nope"}))
    with pytest.raises(SystemExit):
        perf.rss_from_scoreboard(bad)


# ---- ci_summary ----------------------------------------------------------------

JOBS = [
    {"name": "test (3.14)", "conclusion": "success", "started_at": "2026-01-01T00:00:00Z", "completed_at": "2026-01-01T00:20:00Z"},
    {"name": "lint", "conclusion": "skipped"},
    {"name": "docs", "conclusion": "failure", "started_at": "2026-01-01T00:00:00Z", "completed_at": "2026-01-01T00:02:00Z"},
]


def test_ci_summary_main(tmp_path, monkeypatch, capsys):
    (tmp_path / ".github").mkdir()
    (tmp_path / ".github" / "ci-budgets.yml").write_text("workflows:\n  tests.yml:\n    test: 10\n    docs: 5\n")
    seen = {}

    class Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return json.dumps({"jobs": JOBS}).encode()

    import urllib.request

    def fake_open(req, timeout):
        seen["auth"] = req.get_header("Authorization")
        seen["url"] = req.full_url
        return Resp()

    monkeypatch.setattr(urllib.request, "urlopen", fake_open)
    argv(monkeypatch, "--workflow", "tests.yml", "--run-id", "9", "--repo-root", tmp_path, "--gh-token", "tok")
    assert ci.main() == 0
    out, err = capsys.readouterr()
    assert "over budget" in out and "test (3.14) took 20.0m" in out and "+10.0m over" in out
    assert "::warning::" in err and seen["auth"] == "Bearer tok" and "/runs/9/jobs" in seen["url"]
    (tmp_path / ".github" / "ci-budgets.yml").write_text("workflows:\n  tests.yml:\n    test: 60\n")
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    argv(monkeypatch, "--workflow", "tests.yml", "--run-id", "9", "--repo-root", tmp_path)
    assert ci.main() == 0
    assert "All jobs within budget" in capsys.readouterr().out and seen["auth"] is None
    assert ci.load_budgets(tmp_path / "nowhere", "tests.yml") == {}


# ---- check_deprecations ------------------------------------------------------

def write_entries(tmp_path, monkeypatch, entries):
    import yaml

    path = tmp_path / "dep.yml"
    path.write_text(yaml.safe_dump({"deprecations": entries}))
    monkeypatch.setattr(dep, "DEPRECATIONS_PATH", path)
    monkeypatch.setattr(dep, "load_entries", lambda p=path: dep.load_entries.__wrapped__(p) if hasattr(dep.load_entries, "__wrapped__") else __import__("yaml").safe_load(p.read_text())["deprecations"])


def entry(surface, status, remove_in):
    return {"surface": surface, "announced_in": "1.0.0", "remove_in": remove_in, "status": status, "notes": "n", "probe": None}


def test_deprecations_main(tmp_path, monkeypatch, capsys):
    argv(monkeypatch)
    monkeypatch.setattr(dep, "load_entries", lambda: [])
    assert dep.main() == 0 and "No deprecation entries" in capsys.readouterr().out
    entries = [entry("old-flag", "pending", "1.5.0"), entry("gone", "removed", "1.2.0")]
    monkeypatch.setattr(dep, "load_entries", lambda: entries)
    assert dep.main() == 0 and "1 pending, 1 removed" in capsys.readouterr().out
    argv(monkeypatch, "--current-version", "1.4.0")
    assert dep.main() == 0
    argv(monkeypatch, "--current-version", "1.5.0")
    assert dep.main() == 1
    assert "OVERDUE" in capsys.readouterr().out
    argv(monkeypatch, "--current-version", "1.5.0", "--dry-run")
    assert dep.main() == 0


def test_deprecations_loader_missing_file(tmp_path):
    assert dep.load_entries(tmp_path / "missing.yml") == []
    assert dep.is_overdue(entry("x", "removed", "0.1.0"), "9.9.9") is False
