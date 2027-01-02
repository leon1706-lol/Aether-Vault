#!/usr/bin/env python3
"""Fails on functions that are the same after renaming: share one instead of keeping copies.

    python scripts/duplication_check.py            # exit 1 and name each copy

Two functions are the same when their code matches after the names they make themselves (the function, its arguments and
local variables) are replaced by their order of appearance and docstrings are dropped. Called names, attribute names,
strings and numbers count: they are what a function does. Functions shorter than `MIN_LINES` lines of code are not looked at."""
from __future__ import annotations

import argparse
import ast
import hashlib
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ("python", "packaging/aether-vault-driver/av_driver", "packaging/aether-vault-plugin-sdk/av_plugin_sdk", "scripts")
MIN_LINES = 4


def _locals(function: ast.AST) -> list[str]:
    """The names the function itself makes, in the order they appear. Everything else (globals, builtins, imports) is
    what it calls, and keeps its name."""
    found: dict[str, None] = {getattr(function, "name", ""): None}
    for node in ast.walk(function):
        if isinstance(node, ast.arg):
            found.setdefault(node.arg)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            found.setdefault(node.id)
        elif isinstance(node, (ast.ExceptHandler, ast.FunctionDef, ast.AsyncFunctionDef)) and node.name:
            found.setdefault(node.name)
    return list(found)


class _Rename(ast.NodeTransformer):
    def __init__(self, function: ast.AST) -> None:
        self.names = {name: f"n{index}" for index, name in enumerate(_locals(function))}

    def visit_Name(self, node: ast.Name) -> ast.Name:
        node.id = self.names.get(node.id, node.id)
        return node

    def visit_arg(self, node: ast.arg) -> ast.arg:
        node.arg, node.annotation = self.names.get(node.arg, node.arg), None
        return node

    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> ast.ExceptHandler:
        if node.name:
            node.name = self.names.get(node.name, node.name)
        self.generic_visit(node)
        return node

    def _function(self, node):
        node.name, node.returns = self.names.get(node.name, node.name), None
        _drop_docstring(node)
        self.generic_visit(node)
        return node

    visit_FunctionDef = visit_AsyncFunctionDef = _function


def _drop_docstring(node) -> None:
    body = node.body
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) and isinstance(body[0].value.value, str):
        node.body = body[1:] or [ast.Pass()]


def shape(node) -> str | None:
    """A digest of what a function does, None for one too short to matter."""
    copy = ast.parse(ast.unparse(node)).body[0]
    _drop_docstring(copy)
    copy.decorator_list = []
    if len(ast.unparse(copy).splitlines()) - 1 < MIN_LINES:
        return None
    return hashlib.sha256(ast.dump(_Rename(copy).visit(copy)).encode()).hexdigest()


def functions_of(path: Path) -> list[tuple[str, str]]:
    """(digest, "file:name") for every function and method of one file."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found = []
    stack = [(tree, "")]
    while stack:
        node, prefix = stack.pop()
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                digest = shape(child)
                if digest:
                    found.append((digest, f"{path.as_posix()}:{prefix}{child.name}"))
                stack.append((child, f"{prefix}{child.name}."))
            elif isinstance(child, ast.ClassDef):
                stack.append((child, f"{prefix}{child.name}."))
            else:
                stack.append((child, prefix))
    return found


def files(root: Path) -> list[Path]:
    return [path for source in SOURCES for path in sorted((root / source).rglob("*.py"))
            if not {"build", "migrations", "__pycache__"} & set(path.relative_to(root).parts)]


def copies(root: Path, workers: int | None = None) -> list[list[str]]:
    """Groups of two or more equal functions, each place relative to `root`."""
    groups: dict[str, list[str]] = {}
    paths = files(root)
    if workers == 1:
        results = map(functions_of, paths)
    else:
        pool = ProcessPoolExecutor(max_workers=workers)
        results = pool.map(functions_of, paths, chunksize=8)
    for found in results:
        for digest, where in found:
            groups.setdefault(digest, []).append(where.removeprefix(root.as_posix() + "/"))
    if workers != 1:
        pool.shutdown()
    return sorted(sorted(places) for places in groups.values() if len(places) > 1)


def main(argv: list[str] | None = None, root: Path = ROOT) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--workers", type=int)
    found = copies(root, parser.parse_args(argv).workers)
    for group in found:
        print("same function:", " = ".join(group))
    if found:
        print(f"{len(found)} copied function(s): share one")
        return 1
    print("no copied functions")
    return 0


if __name__ == "__main__":  # pragma: no cover - exercised through main()
    sys.exit(main())
