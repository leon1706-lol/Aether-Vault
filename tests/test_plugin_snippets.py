"""Every plugin call shown on the website, in the docs and in the README takes arguments the code really has."""
from __future__ import annotations

import ast
import html
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLUGINS = ROOT / "python" / "av_plugins"


def signatures() -> dict[str, set[str]]:
    """Class or function name -> the keyword names it takes, read from the source so no framework is needed."""
    known: dict[str, set[str]] = {}
    for path in PLUGINS.glob("*.py"):
        for node in ast.parse(path.read_text(encoding="utf-8")).body:
            function = node
            if isinstance(node, ast.ClassDef):
                function = next((n for n in node.body if isinstance(n, ast.FunctionDef) and n.name == "__init__"), None)
            if isinstance(node, (ast.ClassDef, ast.FunctionDef)) and isinstance(function, ast.FunctionDef):
                names = {a.arg for a in (*function.args.args, *function.args.kwonlyargs)} - {"self"}
                known.setdefault(node.name, set()).update(names)
    known["AetherVaultCommitOperator"].add("task_id")  # every Airflow operator takes it through **kwargs
    return known


def calls(text: str) -> list[tuple[str, list[str]]]:
    found = []
    for match in re.finditer(r"\b(AetherVault\w*|aether_vault_callback|save_model|save_adapter|save_state|commit_task)\(", text):
        depth, end = 1, match.end()
        while end < len(text) and depth:
            depth += {"(": 1, ")": -1}.get(text[end], 0)
            end += 1
        inside = text[match.end():end - 1]
        found.append((match.group(1), re.findall(r"(?:^|,)\s*(\w+)\s*=(?!=)", inside)))
    return found


def test_every_snippet_uses_real_arguments():
    known = signatures()
    pages = [ROOT / "README.md", *(ROOT / "docs").rglob("*.md"), *(ROOT / "website" / "templates").glob("*.html")]
    checked = 0
    for page in pages:
        text = html.unescape(re.sub(r"<[^>]+>", " ", page.read_text(encoding="utf-8")))
        for name, keywords in calls(text):
            if name not in known:
                continue
            checked += 1
            assert set(keywords) <= known[name], f"{page.relative_to(ROOT)}: {name}() has no {set(keywords) - known[name]}"
    assert checked >= 8


def test_the_check_finds_a_wrong_argument():
    assert calls('Trainer(callbacks=[AetherVaultCallback(repo=".", metrics=["val_loss"])])') == [
        ("AetherVaultCallback", ["repo", "metrics"])]
    assert "repo" not in signatures()["AetherVaultCallback"]
