"""Every module under python/ is named by some test (imported, or for a command module invoked by its command name),
or sits in a frozen list that may only shrink: write the missing test, then delete the line."""
from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_PACKAGES = ("av_core", "av_engine", "av_areas", "av_cli", "av_sdk", "av_server", "av_plugins")

# cmd_* modules whose commands are not named after the module.
_COMMANDS = {"shell": ("completion", "help"), "machine": ("hardware",), "cmd_machine": ("migrate", "hardware"), "cmd_maintenance": ("gc",),
             "cmd_integrations": ("handoff", "import-lightning", "webui"), "imports": ("import-lightning",)}

# Frozen: modules still without a direct test. It may only shrink.
_UNTESTED: set[str] = set()


def _tests_text() -> str:
    return "\n".join(p.read_text(encoding="utf-8", errors="ignore") for p in (ROOT / "tests").rglob("*.py")
                     if p.name != "test_module_has_test.py")


def _modules() -> list[str]:
    out = []
    for pkg in _PACKAGES:
        for path in sorted((ROOT / "python" / pkg).rglob("*.py")):
            rel = path.relative_to(ROOT / "python")
            if "__pycache__" in rel.parts or "migrations" in rel.parts or path.name == "__init__.py":
                continue
            out.append(".".join(rel.with_suffix("").parts))
    return out


def _public_names(module: str) -> list[str]:
    path = ROOT / "python" / Path(*module.split("."))
    tree = ast.parse(path.with_suffix(".py").read_text(encoding="utf-8"))
    return [n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and not n.name.startswith("_")]


def _covered(module: str, text: str) -> bool:
    short = module.rsplit(".", 1)[-1]
    parent = module.rsplit(".", 1)[0]
    if re.search(r"\b" + re.escape(module) + r"\b", text) or re.search(r"python\." + re.escape(module) + r"\b", text):
        return True
    if re.search(r"from\s+" + re.escape(parent) + r"\s+import[^\n]*\b" + re.escape(short) + r"\b", text):
        return True
    if re.search(r"from\s+\.+\s*import[^\n]*\b" + re.escape(short) + r"\b", text) or re.search(r"import\s+(?:av_\w+\.)?" + re.escape(short) + r"\b", text):
        return True
    if re.search(r"(?:from|import)\s+[\w.]+\s+import\s+\(?[^)]*?\b" + re.escape(short) + r"\b", text, re.S):
        return True
    for name in _public_names(module):
        if len(name) > 6 and re.search(r"from\s+[\w.]*av_\w+[\w.]*\s+import\s+\(?[^)]*?\b" + re.escape(name) + r"\b", text, re.S):
            return True
    command_part = module.split(".")[-2:-1] == ["command"]  # an area's command, run by its name like a cmd_* one
    if short.startswith("cmd_") or command_part:
        for name in _COMMANDS.get(short, (short if command_part else short[4:],)):
            if re.search(r"[\"']" + re.escape(name) + r"[\"']", text) or re.search(r"\bav\s+" + re.escape(name) + r"\b", text):
                return True
    return False


def test_every_module_is_named_by_a_test_or_frozen():
    text = _tests_text()
    uncovered = {m for m in _modules() if not _covered(m, text)}
    assert uncovered - _UNTESTED == set(), "add a test for these modules"
    assert _UNTESTED - uncovered == set(), "these are covered now: delete them from _UNTESTED"
