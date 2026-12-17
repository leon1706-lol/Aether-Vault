"""V1.11.0: everything a user can meet is documented, and no price is typed by hand."""
import json
import re
import subprocess
from pathlib import Path

import click

ROOT = Path(__file__).resolve().parents[1]
_GENERATED = re.compile(r"<!-- AV:(\w+)_START\b.*?<!-- AV:\1_END -->", re.S)
_VARIABLE = re.compile(r"""(?:environ(?:\.get)?[\[(]|getenv\(|secret\()\s*["'](AV_[A-Z0-9_]+)["']""")


def read(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def markdown() -> list[Path]:
    out = subprocess.run(["git", "ls-files", "*.md"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    return [ROOT / p for p in out.split("\n") if p and (ROOT / p).is_file()]


def test_every_command_is_in_the_cli_reference():
    from python.av_cli.main import cli

    reference = read("docs/reference/cli.md")
    ctx = click.Context(cli)
    missing = [name for name in cli.list_commands(ctx) if f"av {name}" not in reference]
    assert missing == []


def test_every_variable_the_code_reads_is_documented():
    used = {name for path in (ROOT / "python").rglob("*.py") for name in _VARIABLE.findall(path.read_text(encoding="utf-8"))}
    reference = read("docs/reference/env-vars.md")
    assert sorted(n for n in used if not re.search(rf"\b{n}\b", reference)) == []


def test_every_exit_code_and_plan_is_documented():
    from python.av_cli.core import _EXIT_CODES

    agents = read("docs/agents/for-agents.md")
    for name, code in _EXIT_CODES.items():
        assert str(code) in agents and name in agents, (name, code)
    pricing = read("docs/pricing.md")
    for plan in json.loads(read("python/av_server/plans.json"))["plans"].values():
        assert f"| {plan['title']} |" in pricing, plan["title"]


def test_no_link_points_at_a_wrong_repository():
    wrong = []
    for path in markdown():
        for owner, repo in re.findall(r"github\.com/(leon1706[\w-]*)/([\w.-]+)", path.read_text(encoding="utf-8")):
            if owner != "leon1706-lol" or repo.removesuffix(".git").rstrip(".") != "Aether-Vault":
                if path.name not in ("CHANGELOG.md", "Probleme.md", "todo.md"):
                    wrong.append(f"{path.relative_to(ROOT)}: {owner}/{repo}")
    assert wrong == []


def test_prices_are_only_in_generated_blocks():
    pages = ["README.md", "LICENSING.md", "docs/pricing.md", *(p.relative_to(ROOT).as_posix()
                                                              for p in (ROOT / "docs" / "legal").glob("*.md"))]
    typed = {page: re.findall(r"(?:€ ?\d[\d,.]*|\d[\d,.]* ?(?:€|EUR\b))", _GENERATED.sub("", read(page))) for page in pages}
    assert {page: found for page, found in typed.items() if found} == {}
