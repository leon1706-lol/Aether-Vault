#!/usr/bin/env python3
"""Moves a module or package to another name and keeps the old one working.

    python scripts/move_module.py av_engine.objstore av_engine.objstore [--dry-run]

The file moves with `git mv`, the old name is listed in `av_core/moved.py` and stays importable as the same module
object, imports and patches in Python and dotted names and paths in other files follow. What it cannot decide is printed and has to be checked by hand."""
from __future__ import annotations

import argparse
import ast
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
#: History stays as it was written.
KEEP = ("development/CHANGELOG.md", "development/Probleme.md", "development/driver-ledger.json",
        "development/phase", "Aether-vault-Obsidian-Vault/", "tests/golden/", "webui/node_modules/")
TEXT = {".cfg", ".json", ".lean", ".md", ".py", ".sh", ".toml", ".ts", ".tsx", ".rs", ".txt", ".yaml", ".yml"}
#: Where the old names are kept.
TABLE = "python/av_core/moved.py"
INSTALL = ["from av_core import moved as _old_names", "", "_old_names.install()  # the 1.16 module names still import"]
_RELATIVE = re.compile(r"^(?P<indent>[ \t]*)from (?P<dots>\.+)(?P<module>[\w.]*) import (?P<names>[^\n(]+?)"
                       r"(?P<comment>[ \t]*#[^\n]*)?$", re.M)
_RELATIVE_LISTED = re.compile(r"^(?P<indent>[ \t]*)from (?P<dots>\.+)(?P<module>[\w.]*) import \(", re.M)


def module_path(root: Path, dotted: str) -> Path:
    """The file or package folder that holds `dotted`, whether or not it exists yet."""
    base = root / "python" / Path(*dotted.split("."))
    return base if base.is_dir() else base.with_suffix(".py")


def tracked(root: Path) -> list[Path]:
    if (root / ".git").exists():
        names = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard"], cwd=root,
                               capture_output=True, text=True, encoding="utf-8", check=True).stdout.splitlines()
    else:
        names = [path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_file()]
    return [root / name for name in names
            if Path(name).suffix in TEXT and not name.startswith(KEEP) and (root / name).is_file()]


def _package_of(root: Path, path: Path) -> list[str]:
    return list(path.relative_to(root / "python").parts[:-1])


def _resolve(package: list[str], dots: str, module: str) -> str:
    base = package[:len(package) - len(dots) + 1]
    return ".".join(base + ([module] if module else []))


def rewrite_relative(text: str, package: list[str], old: str, new: str) -> str:
    """`from . import x` and `from .x import y` written inside `package` that mean `old`, now naming `new`."""
    parent, _, leaf = old.rpartition(".")
    new_parent, _, new_leaf = new.rpartition(".")

    def replace(match: re.Match) -> str:
        indent, names, comment = match["indent"], match["names"].strip(), match["comment"] or ""
        target = _resolve(package, match["dots"], match["module"])
        if target == old or target.startswith(old + "."):
            return f"{indent}from {new}{target[len(old):]} import {names}{comment}"
        listed = [name.strip() for name in names.split(",")]
        hit = [name for name in listed if target == parent and name.split(" as ")[0] == leaf]
        if not hit:
            return match[0]
        alias = hit[0].partition(" as ")[2] or leaf
        moved = f"{indent}from {new_parent} import {new_leaf}" + ("" if alias == new_leaf else f" as {alias}")
        rest = [name for name in listed if name not in hit]
        keep = f"\n{indent}from {match['dots']}{match['module']} import {', '.join(rest)}{comment}" if rest else ""
        return moved + comment + keep

    def listed_from_old(match: re.Match) -> str:
        target = _resolve(package, match["dots"], match["module"])
        if target == old or target.startswith(old + "."):
            return f"{match['indent']}from {new}{target[len(old):]} import ("
        return match[0]

    return _RELATIVE_LISTED.sub(listed_from_old, _RELATIVE.sub(replace, text))


def rewrite_absolute(text: str, old: str, new: str) -> str:
    """Dotted names, paths and `from package import name` lines."""
    parent, _, leaf = old.rpartition(".")
    new_parent, _, new_leaf = new.rpartition(".")
    text = re.sub(rf"(?<![\w]){re.escape(old)}(?![\w])", new, text)
    old_path, new_path = "/".join(old.split(".")), "/".join(new.split("."))
    text = re.sub(rf"(?<![\w]){re.escape(old_path)}(?=\.py|/|\b)", new_path, text)

    def replace(match: re.Match) -> str:
        indent, prefix, names = match["indent"], match["prefix"] or "", match["names"]
        comment = ""
        if "#" in names:
            names, _, comment = names.partition("#")
            comment = "  #" + comment
        listed = [name.strip() for name in names.split(",")]
        hit = [name for name in listed if name.split(" as ")[0] == leaf]
        if not hit:
            return match[0]
        alias = hit[0].partition(" as ")[2] or leaf
        moved = f"{indent}from {prefix}{new_parent} import {new_leaf}" + ("" if alias == new_leaf else f" as {alias}")
        rest = [name for name in listed if name not in hit]
        keep = f"\n{indent}from {prefix}{parent} import {', '.join(rest)}{comment}" if rest else ""
        return moved + comment + keep

    return re.sub(rf"^(?P<indent>[ \t]*)from (?P<prefix>python\.)?{re.escape(parent)} import (?P<names>[^\n(]+)$",
                  replace, text, flags=re.M)


def keep_neighbours(text: str, package: list[str], old: str) -> str:
    """The relative imports of a moved file still mean the neighbours of its old place."""

    def replace(match: re.Match) -> str:
        target = _resolve(package, match["dots"], match["module"])
        if target == old or target.startswith(old + "."):
            return match[0]
        return f"{match['indent']}from {target} import {match['names'].strip()}{match['comment'] or ''}"

    def listed(match: re.Match) -> str:
        target = _resolve(package, match["dots"], match["module"])
        return match[0] if target == old or target.startswith(old + ".") else f"{match['indent']}from {target} import ("

    return _RELATIVE_LISTED.sub(listed, _RELATIVE.sub(replace, text))


def leftovers(text: str, old: str) -> list[str]:
    """Lines that still look as if they mean the old name: multi-line imports, names built from strings."""
    parent, _, leaf = old.rpartition(".")
    package = parent.split(".")[0]
    found = re.findall(rf"^.*\b{package}\b.*\b{leaf}\b.*$", text, flags=re.M)
    block = re.search(rf"^[ \t]*from (?:python\.)?(?:{re.escape(parent)}|\.) import \(([^)]*)\)", text, flags=re.M)
    if block and re.search(rf"\b{leaf}\b", block[1]):
        found.append(block[0].splitlines()[0] + f" ... {leaf}")
    return [line.strip()[:160] for line in found]


def move(root: Path, old: str, new: str, dry_run: bool = False) -> tuple[list[str], list[str]]:
    """(changed files, lines to check by hand)."""
    source = module_path(root, old)
    if not source.exists():
        raise SystemExit(f"{old} does not exist")
    target = root / "python" / Path(*new.split("."))
    target = target if source.is_dir() else target.with_suffix(".py")
    if target.exists():
        raise SystemExit(f"{new} already exists")
    changed, unsure = [], []
    moved_from = {source} if source.is_file() else set(source.rglob("*.py"))
    for path in tracked(root):
        before = path.read_bytes().decode("utf-8", errors="surrogateescape")
        text = before.replace("\r\n", "\n")
        inside = path.suffix == ".py" and (root / "python") in path.parents
        if inside and path in moved_from:
            text = keep_neighbours(text, _package_of(root, path), old)
        elif inside:
            text = rewrite_relative(text, _package_of(root, path), old, new)
        text = rewrite_absolute(text, old, new)
        unsure += [f"{path.relative_to(root).as_posix()}: {line}" for line in leftovers(text, old)]
        if text != before.replace("\r\n", "\n"):
            changed.append(path.relative_to(root).as_posix())
            if not dry_run:
                end = "\r\n" if "\r\n" in before else "\n"
                path.write_bytes(text.replace("\n", end).encode("utf-8", errors="surrogateescape"))
    if not dry_run:
        _relocate(root, source, target, new)
    return changed, unsure


def _relocate(root: Path, source: Path, target: Path, new: str) -> None:
    missing = []
    folder = target.parent
    while folder != root / "python" and not (folder / "__init__.py").exists():
        missing.append(folder)
        folder = folder.parent
    target.parent.mkdir(parents=True, exist_ok=True)
    for folder in missing:
        (folder / "__init__.py").write_bytes(f'"""The `{folder.name}` package."""\n'.encode())
    if (root / ".git").exists():
        subprocess.run(["git", "mv", str(source), str(target)], cwd=root, check=True)
    else:
        shutil.move(source, target)
    old = ".".join(source.relative_to(root / "python").with_suffix("").parts)
    inside = None
    if target.is_dir():  # every module of the package keeps its old name too
        inside = sorted(".".join(part for part in module.relative_to(target).with_suffix("").parts if part != "__init__")
                        for module in target.rglob("*.py"))
        if source.is_dir():  # only caches are left behind
            shutil.rmtree(source)
    _remember(root, old, new, inside)


def _edit(path: Path, change) -> None:
    raw = path.read_bytes().decode("utf-8")
    text = change(raw.replace("\r\n", "\n"))
    path.write_bytes((text.replace("\n", "\r\n") if "\r\n" in raw else text).encode("utf-8"))


def _remember(root: Path, old: str, new: str, inside: list[str] | None) -> None:
    """Adds the old name to the table of av_core and has its top package install it."""

    def table(text: str) -> str:
        start = text.index("MOVED = {\n") + len("MOVED = {\n")
        end = text.index("\n}", start - 1) + 1
        rows = dict(re.findall(r'"([\w.]+)": "([\w.]+)",', text[start:end]))
        rows[old] = new
        rows.update({f"{old}.{name}": f"{new}.{name}" for name in inside or () if name})
        text = text[:start] + "".join(f'    "{key}": "{value}",\n' for key, value in sorted(rows.items())) + text[end:]
        if inside is not None:
            packages = re.search(r"^PACKAGES = frozenset\(\{(.*)\}\)$", text, flags=re.M)
            names = sorted(set(re.findall(r'"([\w.]+)"', packages[1])) | {old})
            line = "PACKAGES = frozenset({" + ", ".join(f'"{name}"' for name in names) + "})"
            text = text[:packages.start()] + line + text[packages.end():]
        return text

    def install(text: str) -> str:
        if INSTALL[-1] in text:
            return text
        head = ast.parse(text).body
        at = 0
        for node in head:
            is_doc = node is head[0] and isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
            if not (is_doc or isinstance(node, ast.ImportFrom) and node.module == "__future__"):
                break
            at = node.end_lineno
        lines = text.split("\n")
        lines[at:at] = ["", *INSTALL] if at else INSTALL
        return "\n".join(lines).rstrip("\n") + "\n"

    _edit(root / TABLE, table)
    top = root / "python" / old.split(".")[0] / "__init__.py"
    if old.count(".") and top.is_file():
        _edit(top, install)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("old")
    parser.add_argument("new")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--root", type=Path, default=ROOT)
    options = parser.parse_args(argv)
    changed, unsure = move(options.root.resolve(), options.old, options.new, options.dry_run)
    print(f"{'would change' if options.dry_run else 'changed'} {len(changed)} files")
    for name in changed:
        print(f"  {name}")
    if unsure:
        print(f"check by hand ({len(unsure)}):")
        for line in unsure:
            print(f"  {line}")
    return 0


if __name__ == "__main__":  # pragma: no cover - exercised through main()
    sys.exit(main())
