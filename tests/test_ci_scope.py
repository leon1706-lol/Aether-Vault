from pathlib import Path

import pytest

from scripts import ci_scope

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize("path,text", [
    ("README.md", True), ("development/testing.md", True), ("docs/a.png", True), ("website/templates/x.html", True),
    (".github/ISSUE_TEMPLATE/bug.yml", True), ("todo.md", True),
    ("python/README.md", False), ("packaging/aether-vault/README.md", False), ("scripts/build_docs.py", False),
    (".github/workflows/tests.yml", False), ("formal/inventory.json", False), ("new-folder/x.txt", False), ("mkdocs.yml", False),
])
def test_only_pure_text_counts_as_text(path, text):
    assert ci_scope.is_text(path) is text


def test_everything_runs_unless_a_pull_request_changes_only_text():
    assert not ci_scope.needs_code_jobs("pull_request", ["README.md", "docs/x.md"])
    assert ci_scope.needs_code_jobs("pull_request", ["README.md", "setup.py"])
    assert ci_scope.needs_code_jobs("pull_request", [])
    assert ci_scope.needs_code_jobs("push", ["README.md"]) and ci_scope.needs_code_jobs("workflow_dispatch", ["README.md"])


def test_the_listed_text_folders_exist():
    for folder in ci_scope.TEXT_FOLDERS:
        assert (ROOT / folder).is_dir(), folder


def test_main_reads_the_diff_for_a_pull_request(monkeypatch, capsys):
    asked: list = []
    monkeypatch.setattr(ci_scope.subprocess, "run", lambda args, **kw: asked.append(args) or type("R", (), {"stdout": "README.md\n\n"})())
    assert ci_scope.main(["pull_request", "--base", "origin/master"]) == 0
    assert capsys.readouterr().out == "code=false\n" and asked[0][-1] == "origin/master...HEAD"
    ci_scope.main(["push"])
    assert capsys.readouterr().out == "code=true\n" and len(asked) == 1
