"""check_advisories and security_status, with stand-ins for git, the scanner and gh."""
from __future__ import annotations

import datetime
import importlib.util
import json
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def load(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


advisories = load("check_advisories")
status = load("security_status")


def done(stdout: str = "", code: int = 0, stderr: str = "") -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess([], code, stdout, stderr)


def report(*groups: tuple[str, str]) -> dict:
    packages = [{"package": {"name": name, "version": "1.0"}, "groups": [{"ids": [f"GHSA-{name}"], "max_severity": score}]}
                for name, score in groups]
    return {"results": [{"source": {"path": "C:\\x\\requirements\\ci\\dev.txt"}, "packages": packages}]}


def test_every_lock_of_this_repository_is_scanned():
    files = advisories.lock_files()
    assert {"requirements/ci/dev.txt", "requirements/lock/main.txt", "webui/package-lock.json",
            "desktop/src-tauri/Cargo.lock", "requirements/docs.txt"} <= set(files)
    assert "requirements/security-constraints.txt" not in files and "requirements.txt" not in files  # floors, not locks


def test_medium_and_unknown_count_and_low_does_not():
    found = advisories.findings(report(("high", "8.1"), ("medium", "4.0"), ("low", "3.9"), ("unknown", "")))
    assert [line.split()[0] for line in found] == ["high", "medium", "unknown"]
    assert "severity unknown" in found[2] and found[0].endswith("C:/x/requirements/ci/dev.txt")
    assert advisories.findings({"results": []}) == [] and advisories.findings({}) == []


def test_an_exception_needs_a_reason_and_an_end(tmp_path):
    config = tmp_path / "osv.toml"
    config.write_text('[[IgnoredVulns]]\nid = "A"\nignoreUntil = 2030-01-01\nreason = "r"\n'
                      '[[IgnoredVulns]]\nid = "B"\nignoreUntil = 2026-01-01\nreason = "r"\n'
                      '[[IgnoredVulns]]\nid = "C"\nreason = "r"\n'
                      '[[IgnoredVulns]]\nid = "D"\nignoreUntil = 2030-01-01T00:00:00\nreason = " "\n', encoding="utf-8")
    problems = advisories.expired(config, datetime.date(2027, 1, 1))
    assert [p.split(":")[0] for p in problems] == ["B", "C", "D"]
    assert advisories.expired(ROOT / "osv-scanner.toml", datetime.date(2026, 12, 31)) == []


def test_scan_names_the_format_of_each_lock_and_fails_when_nothing_was_checked(monkeypatch):
    seen = []

    def fake(command, **kwargs):
        seen.append(command)
        return done(json.dumps(report()), code=1)

    monkeypatch.setattr(advisories.subprocess, "run", fake)
    assert advisories.scan("osv", ["requirements/ci/dev.txt", "webui/package-lock.json"]) == report()
    assert "requirements.txt:requirements/ci/dev.txt" in seen[0] and seen[0][-1] == "webui/package-lock.json"
    monkeypatch.setattr(advisories.subprocess, "run", lambda command, **kwargs: done(code=127, stderr="no such file"))
    with pytest.raises(SystemExit, match="no such file"):
        advisories.scan("osv", [])


@pytest.mark.parametrize("groups,code", [((), 0), ((("high", "9.0"),), 1)])
def test_main(groups, code, monkeypatch, capsys):
    monkeypatch.setattr(advisories, "lock_files", lambda: ["requirements/ci/dev.txt"])
    monkeypatch.setattr(advisories, "scan", lambda scanner, files: report(*groups))
    assert advisories.main([]) == code
    assert f"1 lock files scanned, {code} problem(s)" in capsys.readouterr().out


def answers(pulls: str = "", alerts: str = "", runs: list | None = None):
    def fake(*args: str) -> str:
        if args[0] == "pr":
            return pulls
        if args[0] == "api":
            return alerts
        return json.dumps(runs or [])

    return fake


def run_of(name: str, conclusion: str, day: int) -> dict:
    return {"workflowName": name, "conclusion": conclusion, "createdAt": f"2026-12-{day:02d}T00:00:00Z"}


def test_only_the_newest_finished_run_of_a_workflow_counts(monkeypatch):
    runs = [run_of("Tests", "failure", 1), run_of("Tests", "success", 2), run_of("Nightly", "success", 1),
            run_of("Nightly", "failure", 2), run_of("Nightly", "cancelled", 3), run_of("Old", "timed_out", 1)]
    monkeypatch.setattr(status, "gh", answers(runs=runs))
    assert status.failed_workflows("master") == ["Nightly: failure", "Old: timed_out"]


def test_quiet_and_open(monkeypatch, capsys):
    monkeypatch.setattr(status, "gh", answers())
    assert status.main([]) == 0
    assert "Dependabot alerts: 0" in capsys.readouterr().out
    monkeypatch.setattr(status, "gh", answers(pulls="#1 Bump x\n", alerts="".join(f"#{n} bad\n" for n in range(25))))
    assert status.main(["--branch", "main"]) == 1
    out = capsys.readouterr().out
    assert "Dependabot pull requests: 1" in out and "... and 5 more" in out and "failed workflows on main: 0" in out


def test_gh_errors_are_said(monkeypatch):
    monkeypatch.setattr(status.subprocess, "run", lambda command, **kwargs: done("a\n\nb\n"))
    assert status.lines_of("x") == ["a", "b"]
    monkeypatch.setattr(status.subprocess, "run", lambda command, **kwargs: done(code=1, stderr="not signed in"))
    with pytest.raises(SystemExit, match="not signed in"):
        status.gh("api", "x")
