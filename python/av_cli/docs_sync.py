"""Logic behind `av docs sync`: refreshes every generated or derived number in the docs from the repo itself.

Works on a source checkout only (it drives `scripts/docs_facts.py` and `scripts/build_docs.py`)."""
from __future__ import annotations

import contextlib
import importlib.util
import io
import re
from pathlib import Path
from types import ModuleType

_BENCH_BLOCK = re.compile(r"(<!-- AV:BENCH_TABLE_START -->\n)(.*?)(\n<!-- AV:BENCH_TABLE_END -->)", re.S)
_MIRRORS = ("docs/testing/benchmarks.md",)  # pages that repeat the README's benchmark table


class NotACheckout(Exception):
    """No Aether-Vault source checkout above the starting directory."""


def find_root(start: Path | None = None) -> Path:
    here = (start or Path.cwd()).resolve()
    for candidate in (here, *here.parents):
        if (candidate / "scripts" / "docs_facts.py").is_file() and (candidate / "mkdocs.yml").is_file():
            return candidate
    raise NotACheckout("run this inside an Aether-Vault source checkout (scripts/docs_facts.py and mkdocs.yml not found)")


def _script(root: Path, name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"_av_docs_{name}", root / "scripts" / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _read(path: Path) -> str:
    return path.read_bytes().decode("utf-8").replace("\r\n", "\n")


def _bench_mirror_problems(root: Path, write: bool) -> list[str]:
    readme = root / "README.md"
    if not readme.is_file():
        return []
    source = _BENCH_BLOCK.search(_read(readme))
    if source is None:
        return []
    problems = []
    for rel in _MIRRORS:
        path = root / rel
        if not path.is_file():
            continue
        text = _read(path)
        updated, n = _BENCH_BLOCK.subn(lambda m: m.group(1) + source.group(2) + m.group(3), text)
        if n and updated != text:
            problems.append(f"{rel}: the benchmark table differs from README.md's")
            if write:
                path.write_bytes(updated.encode("utf-8"))
    return problems


def sync(root: Path, write: bool) -> dict:
    """`{"stale": [...], "changed": [...]}`: what was out of date, and (with `write`) what was rewritten."""
    stale: list[str] = []
    facts = _script(root, "docs_facts")
    stale += facts.sync(False)
    build = _script(root, "build_docs")
    captured = io.StringIO()
    with contextlib.redirect_stderr(captured), contextlib.redirect_stdout(io.StringIO()):
        build.main(["--check"])
    stale += [line for line in captured.getvalue().splitlines() if line.strip()]
    stale += _bench_mirror_problems(root, write=False)
    if write and stale:
        facts.sync(True)
        with contextlib.redirect_stdout(io.StringIO()):
            build.main([])
        _bench_mirror_problems(root, write=True)
    return {"stale": stale, "changed": stale if write else []}
