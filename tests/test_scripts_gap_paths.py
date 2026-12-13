"""scripts/: documentation generators, the type-check wrapper, mutation sampling, attestation backfill and repo settings."""
import importlib.util
import json
import subprocess
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def load(name):
    spec = importlib.util.spec_from_file_location(f"gap_{name}", ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_typecheck_runs_mypy_over_the_contract_modules(monkeypatch):
    module = load("typecheck")
    seen = []
    monkeypatch.setattr(subprocess, "run", lambda cmd, cwd: seen.append(cmd) or types.SimpleNamespace(returncode=3))
    assert module.main() == 3 and seen[0][1:3] == ["-m", "mypy"] and seen[0][3:] == module.MODULES


def test_http_page_and_env_page_refuse_to_build_from_a_broken_environment(tmp_path, monkeypatch):
    module = load("build_docs")
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: None)
    with pytest.raises(SystemExit, match="httpx is missing"):
        module.http_page()
    monkeypatch.undo()
    (tmp_path / "development").mkdir()
    (tmp_path / "development" / "infrastructure.md").write_text("no block here\n")
    monkeypatch.setattr(module, "ROOT", tmp_path)
    with pytest.raises(SystemExit, match="no environment-variable block"):
        module.env_page()


def test_build_docs_rewrites_only_what_is_stale(tmp_path, monkeypatch, capsys):
    module = load("build_docs")
    mkdocs = tmp_path / "mkdocs.yml"
    mkdocs.write_bytes((f"nav:\n{module.NAV_START}      - old: reference/old.md\n{module.NAV_END}tail\n").encode())
    readme = tmp_path / "README.md"
    readme.write_bytes(b"readme\r\n")
    reference = tmp_path / "reference"
    reference.mkdir()
    (reference / "stray.md").write_text("x")
    page = reference / "cli.md"
    monkeypatch.setattr(module, "MKDOCS", mkdocs)
    monkeypatch.setattr(module, "README", readme)
    monkeypatch.setattr(module, "REFERENCE", reference)
    monkeypatch.setattr(module, "ROOT", tmp_path)
    monkeypatch.setattr(module, "expected_files", lambda: {page: "fresh page\n"})
    monkeypatch.setattr(module, "readme_expected", lambda text: "fresh readme\n")
    assert module.main(["--check"]) == 1
    err = capsys.readouterr().err
    assert "nav is stale" in err and "cli.md is missing or stale" in err and "README.md" in err and "stray.md documents nothing" in err
    assert page.exists() is False
    assert module.main([]) == 0
    assert page.read_text() == "fresh page\n" and readme.read_bytes() == b"fresh readme\r\n"
    assert module.nav_block() in mkdocs.read_bytes().decode()
    assert "docs ready: 1 generated pages" in capsys.readouterr().out
    assert module.main(["--check"]) == 1


def test_docs_facts_reports_unknown_markers_and_lists_values(tmp_path, monkeypatch, capsys):
    module = load("docs_facts")
    with pytest.raises(KeyError):
        module._assigned_dict_keys(ROOT / "scripts" / "docs_facts.py", "NO_SUCH_NAME")
    page = tmp_path / "p.md"
    page.write_text("<!--fact:nope-->1<!--/fact--> <!--fact:a-->2<!--/fact-->")
    monkeypatch.setattr(module, "compute", lambda: {"a": "3"})
    monkeypatch.setattr(module, "doc_files", lambda: [page])
    assert module.main([]) == 1
    printed = capsys.readouterr().out
    assert "unknown fact 'nope'" in printed and "a is '2', should be '3'" in printed
    assert module.main(["--list"]) == 0 and "a = 3" in capsys.readouterr().out
    assert module.main(["--write"]) == 0 and "<!--fact:a-->3<!--/fact-->" in page.read_text()


def test_mutation_sampling_respects_function_restrictions(tmp_path, monkeypatch):
    module = load("mutation_check")
    source = "def keep(x):\n    return x + 2\n\n\ndef other(x):\n    return x - 5\n"
    found = module.sites(source)
    assert {s.line for s in found} == {2, 6}
    assert {s.line for s in module.restrict(source, found, frozenset({"keep"}))} == {2}
    (tmp_path / "m.py").write_text(source, encoding="utf-8")
    monkeypatch.setattr(module, "ROOT", tmp_path)
    monkeypatch.setattr(module, "ONLY_FUNCTIONS", {"m.py": frozenset({"keep"})})
    outcomes = iter([True, False, True, False, True])
    monkeypatch.setattr(module, "run_tests", lambda tests, timeout: next(outcomes))
    result = module.check_file("m.py", ("t.py",), limit=5, seed=1, timeout=1, emit=lambda line: None)
    assert result["sites"] == 2 and result["tried"] == 2 and result["killed"] == 1 and result["survived"] == 1
    assert (tmp_path / "m.py").read_text() == source


def test_attestation_backfill_failure_modes(tmp_path):
    module = load("backfill_attestations")
    done = module._run([sys.executable, "-c", "print('ok')"], tmp_path)
    assert done.stdout.strip() == "ok"

    def runner(script):
        def run(cmd, cwd):
            code, out = script(cmd)
            return types.SimpleNamespace(returncode=code, stdout=out, stderr="")

        return run

    listing = lambda cmd: (0, json.dumps([{"tagName": "v1"}])) if cmd[2] == "list" else (1, "")
    with pytest.raises(RuntimeError, match="gh release view v1 failed"):
        module.list_releases("o/r", 5, runner(listing), tmp_path)
    release = {"tag": "v1", "assets": ["aether-vault-1.tar.gz"]}
    fail_at = lambda word: runner(lambda cmd: (1, "") if word in cmd else (0, ""))
    assert module.backfill_one({"tag": "v1", "assets": ["x.whl"]}, "o/r", True, fail_at("none"), tmp_path) == "no-sdist"
    assert module.backfill_one(release, "o/r", True, fail_at("download"), tmp_path) == "no-sdist"
    assert module.backfill_one(release, "o/r", True, runner(lambda cmd: (0, "")), tmp_path) == "no-attestation"
    (tmp_path / "sha256-abc.jsonl").write_text("{}")
    assert module.backfill_one(release, "o/r", True, fail_at("verify"), tmp_path) == "verify-failed"
    assert module.backfill_one(release, "o/r", True, fail_at("upload"), tmp_path) == "verify-failed"
    assert module.backfill_one(release, "o/r", True, runner(lambda cmd: (0, "")), tmp_path) == "uploaded"


def test_attestation_backfill_script_fails_on_a_bad_verify(tmp_path, capsys):
    module = load("backfill_attestations")
    (tmp_path / "x").write_text("")

    def run(cmd, cwd):
        if cmd[:3] == ["gh", "release", "list"]:
            return types.SimpleNamespace(returncode=0, stdout=json.dumps([{"tagName": "v1"}]), stderr="")
        if cmd[:3] == ["gh", "release", "view"]:
            return types.SimpleNamespace(returncode=0, stdout=json.dumps({"assets": [{"name": "a.tar.gz"}]}), stderr="")
        if cmd[:3] == ["gh", "attestation", "download"]:
            (cwd / "sha256-1.jsonl").write_text("{}")
        return types.SimpleNamespace(returncode=1 if cmd[:3] == ["gh", "attestation", "verify"] else 0, stdout="", stderr="")

    assert module.main(["--apply"], run=run) == 1
    assert "v1: verify-failed" in capsys.readouterr().out


def test_repo_settings_need_required_checks(tmp_path, monkeypatch, capsys):
    module = load("apply_repo_settings")
    assert module._run([sys.executable, "-c", "print('ok')"]).stdout.strip() == "ok"
    monkeypatch.setattr(module, "required_checks", lambda: [])
    assert module.main([]) == 1 and "no required checks" in capsys.readouterr().err
    monkeypatch.setattr(module, "required_checks", lambda: ["c"])
    bad = lambda cmd, stdin: types.SimpleNamespace(returncode=1, stdout="", stderr="boom")
    with pytest.raises(RuntimeError, match="boom"):
        module.main(["--apply"], run=bad)
