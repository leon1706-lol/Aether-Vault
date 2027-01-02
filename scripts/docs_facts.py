#!/usr/bin/env python3
"""Computed facts for the docs. A fact is written `<!--fact:NAME-->value<!--/fact-->` and checked against the repo;
`--write` rewrites the values, the default mode fails on any stale one. Facts: tests.files, cli.commands,
exit_codes.count, formal.specs, formal.theorems, fuzz.targets, benchmarks.count, schemas.count, migrations.head, release.version."""
from __future__ import annotations

import ast
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_FACT = re.compile(r"<!--fact:([\w.]+)-->(.*?)<!--/fact-->", re.S)
_THEOREM = re.compile(r"^\s*(?:theorem|lemma)\s", re.M)


def _assigned_dict_keys(path: Path, name: str) -> list:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if any(isinstance(t, ast.Name) and t.id == name for t in targets) and isinstance(node.value, ast.Dict):
                return [ast.literal_eval(k) for k in node.value.keys]
    raise KeyError(name)


def _cli_leaf_count() -> int:
    sys.path.insert(0, str(ROOT / "python"))
    import click

    from av_cli import main as main_module

    root = main_module.cli

    def leaves(command, ctx) -> int:
        if isinstance(command, click.Group):
            names = command.list_commands(ctx)
            return sum(leaves(command.get_command(ctx, n), ctx) for n in names) or 1
        return 1

    return leaves(root, click.Context(root))


def _lite_command_count() -> int:
    """Read from the source, like the other facts: importing av_cli is not needed."""
    tree = ast.parse((ROOT / "python" / "av_areas" / "registry.py").read_text(encoding="utf-8"))
    table = next(node.value for node in tree.body if isinstance(node, ast.Assign) and node.targets[0].id == "COMMANDS")
    return sum(1 for entry in ast.literal_eval(table).values() if entry[2] == "lite")


def _lean_specs() -> list[Path]:
    return sorted(p for p in (ROOT / "formal" / "AetherVaultFormal").glob("*.lean") if p.stem not in ("GenCases", "GenDriverCases", "Smoke"))


_RELEASE = re.compile(r"^## (?:v(\d+\.\d+\.\d+)\b|Phase \d+ .*?\(v(\d+\.\d+\.\d+)\))", re.M)


def _latest_release() -> str:
    """Highest version named by a CHANGELOG heading (`## v1.10.0 ...` or the older `## Phase N ... (v1.9.1)`)."""
    text = (ROOT / "development" / "CHANGELOG.md").read_text(encoding="utf-8")
    versions = [tuple(int(p) for p in (a or b).split(".")) for a, b in _RELEASE.findall(text)]
    return ".".join(str(p) for p in max(versions)) if versions else ""


def compute() -> dict[str, str]:
    heads = sorted(p.stem for p in (ROOT / "python" / "av_server" / "migrations" / "versions").glob("[0-9]*.py"))
    return {
        "tests.files": str(len(list((ROOT / "tests").glob("test_*.py")))),
        "cli.commands": str(_cli_leaf_count()),
        "editions.lite_commands": str(_lite_command_count()),
        "exit_codes.count": str(len(set(_assigned_dict_keys(ROOT / "python" / "av_core" / "errors.py", "EXIT_CODES")))),
        "formal.specs": str(len(_lean_specs())),
        "formal.theorems": str(sum(len(_THEOREM.findall(p.read_text(encoding="utf-8"))) for p in _lean_specs())),
        "fuzz.targets": str(len([d for d in (ROOT / "fuzz" / "corpus").iterdir() if d.is_dir()])),
        "benchmarks.count": str(len(list((ROOT / "benchmarks").glob("bench_*.py")))),
        "schemas.count": str(len(list((ROOT / "python" / "av_cli" / "schemas").glob("*.json")))),
        "migrations.head": heads[-1].split("_")[0] if heads else "",
        "release.version": _latest_release(),
    }


def doc_files() -> list[Path]:
    out = subprocess.run(["git", "ls-files", "*.md"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split("\n")
    extra = subprocess.run(["git", "ls-files", "--others", "--exclude-standard", "*.md"], cwd=ROOT, capture_output=True, text=True,
                           check=True).stdout.split("\n")
    return sorted(ROOT / p for p in set(out + extra) if p and not p.startswith(("Aether-vault-Obsidian-Vault/", "development/PLAN-")) and (ROOT / p).is_file())


def _rel(path: Path) -> Path:
    try:
        return path.relative_to(ROOT)
    except ValueError:
        return path


def sync(write: bool) -> list[str]:
    facts, problems = compute(), []
    for path in doc_files():
        text = path.read_text(encoding="utf-8")

        def fix(match: re.Match, path: Path = path) -> str:
            name, value = match.group(1), match.group(2)
            if name not in facts:
                problems.append(f"{_rel(path)}: unknown fact '{name}'")
                return match.group(0)
            if value != facts[name]:
                problems.append(f"{_rel(path)}: {name} is {value!r}, should be {facts[name]!r}")
            return f"<!--fact:{name}-->{facts[name]}<!--/fact-->"

        new = _FACT.sub(fix, text)
        if write and new != text:
            path.write_bytes(new.encode("utf-8"))
    return [] if write else problems


def main(argv: list[str]) -> int:
    if "--list" in argv:
        for name, value in compute().items():
            print(f"{name} = {value}")
        return 0
    problems = sync("--write" in argv)
    for p in problems:
        print(p)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
