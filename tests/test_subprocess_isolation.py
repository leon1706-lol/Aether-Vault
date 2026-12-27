"""Tests that spawn a process running Python/`av` code must pass `env=`.

A bare `os.environ` child reaches the owner's real `~/.aether-vault` and the live registry
on localhost:8000, so "offline" commits really push. Build the env with
`_isolated_env.subprocess_env(home)`. Calls that only run `git`/`bash`/`docker`, or that
carry `# isolation: ok - <reason>` on the call's first line, are exempt.
"""
import ast
from pathlib import Path

TESTS = Path(__file__).parent
_SPAWNERS = {"Popen", "run", "check_output", "check_call", "call"}
_EXEMPT_FIRST = {"git", "docker", "npm", "node", "BASH", "bash", "kubectl"}


def _is_subprocess_call(node: ast.Call) -> bool:
    f = node.func
    return isinstance(f, ast.Attribute) and f.attr in _SPAWNERS and isinstance(f.value, ast.Name) and f.value.id == "subprocess"


def _runs_python_or_av(call: ast.Call) -> bool:
    if not call.args or not isinstance(call.args[0], (ast.List, ast.Tuple)) or not call.args[0].elts:
        return False
    first = call.args[0].elts[0]
    if isinstance(first, ast.Constant):
        return first.value not in _EXEMPT_FIRST
    if isinstance(first, ast.Name) and first.id in _EXEMPT_FIRST:
        return False
    return True


def violations(source: str, filename: str = "<src>") -> list[str]:
    lines = source.splitlines()
    found = []
    for node in ast.walk(ast.parse(source)):
        if not (isinstance(node, ast.Call) and _is_subprocess_call(node) and _runs_python_or_av(node)):
            continue
        if any(k.arg == "env" or k.arg is None for k in node.keywords):
            continue
        if "isolation: ok" in lines[node.lineno - 1]:
            continue
        found.append(f"{filename}:{node.lineno}")
    return found


def test_every_python_or_av_subprocess_passes_env():
    bad = []
    for path in sorted(TESTS.glob("test_*.py")):
        if path.name == Path(__file__).name:
            continue
        bad += violations(path.read_text(encoding="utf-8"), path.name)
    assert not bad, "subprocess without env= (use _isolated_env.subprocess_env): " + ", ".join(bad)


def test_the_scanner_flags_a_bare_spawn_and_accepts_the_safe_forms():
    assert violations("import subprocess, sys\nsubprocess.run([sys.executable, '-c', 'x'])\n")
    assert not violations("import subprocess, sys\nsubprocess.run([sys.executable, '-c', 'x'], env=e)\n")
    assert not violations("import subprocess\nsubprocess.run(['git', 'init'])\n")
    assert not violations("import subprocess, sys\nsubprocess.run([sys.executable, '-c', 'x'])  # isolation: ok - import probe\n")


def test_a_test_cannot_reach_the_developers_registry():
    import socket

    import pytest
    from conftest import LIVE_REGISTRY_ALLOWED

    if LIVE_REGISTRY_ALLOWED:
        pytest.skip("a live registry was asked for")
    with pytest.raises(ConnectionRefusedError, match="AV_TEST_LIVE_REGISTRY"):
        socket.create_connection(("127.0.0.1", 8000), timeout=2)
