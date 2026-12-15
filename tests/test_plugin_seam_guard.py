"""Framework plugins reach the repository only through av_plugins._shared: no CLI hop, no chdir, no direct core commit."""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

PLUGINS = Path(__file__).resolve().parent.parent / "python" / "av_plugins"
MODULES = sorted(p for p in PLUGINS.glob("*.py") if p.name not in ("__init__.py", "_shared.py"))
FORBIDDEN_CALLS = {"chdir", "system", "Popen", "run", "check_output", "check_call", "main", "invoke", "commit_staged"}
FORBIDDEN_IMPORTS = {"subprocess", "click", "av_cli.main", "av_cli.core"}


def _violations(path: Path) -> list[str]:
    found = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Call):
            name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
            if name in FORBIDDEN_CALLS:
                found.append(f"{path.name}:{node.lineno} calls {name}()")
        names = []
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [node.module or ""]
        found += [f"{path.name}:{node.lineno} imports {n}" for n in names if n in FORBIDDEN_IMPORTS]
    return found


def test_there_are_plugins_to_check():
    assert {p.stem for p in MODULES} >= {"lightning", "transformers", "mlflow", "pytorch"}


@pytest.mark.parametrize("path", MODULES, ids=lambda p: p.stem)
def test_plugin_uses_only_the_shared_seam(path):
    assert _violations(path) == []


def test_the_guard_catches_a_violation(tmp_path):
    bad = tmp_path / "bad.py"
    bad.write_bytes(b"import subprocess\nimport os\nos.chdir('.')\nsubprocess.run(['av'])\n")
    assert len(_violations(bad)) == 3
