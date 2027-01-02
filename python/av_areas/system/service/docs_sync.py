"""Logic behind `av docs sync`: refreshes every generated or derived number in the docs from the repo itself.

Works on a source checkout only (it drives `scripts/docs_facts.py` and `scripts/build_docs.py`)."""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import re
from pathlib import Path
from types import ModuleType

from av_core.errors import AVError

from .. import contracts

_BENCH_BLOCK = re.compile(r"(<!-- AV:BENCH_TABLE_START -->\n)(.*?)(\n<!-- AV:BENCH_TABLE_END -->)", re.S)
_MIRRORS = ("docs/testing/benchmarks.md",)  # pages that repeat the README's benchmark table


_PRICE_BLOCK = re.compile(r"(<!-- AV:PRICING_START -->\n)(.*?)(\n?<!-- AV:PRICING_END -->)", re.S)
_PRICE_PAGES = ("README.md", "docs/pricing.md")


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


def _euros(cents: int) -> str:
    whole, rest = divmod(cents, 100)
    return f"€{whole:,}" + (f".{rest:02d}" if rest else "")


def _storage(gb: int) -> str:
    return f"{gb // 1000:,} TB" if gb >= 1000 else f"{gb} GB"


def price_table(catalog: dict) -> str:
    """The plans as README.md and docs/pricing.md show them, so no price is ever typed by hand."""
    rows = ["| Plan | Per month, net | Users | Cloud storage | Support answers within |", "|---|---|---|---|---|"]
    for plan_id in catalog["order"]:
        plan = catalog["plans"][plan_id]
        base, per_user, included = plan["base"], plan["per_user"], plan["included_users"]
        if per_user and not base:
            price, users = f"{_euros(per_user)} per user", f"up to {plan['max_users']}"
        elif per_user:
            price, users = _euros(base), f"{included} included, then {_euros(per_user)} each"
        else:
            price = "free" if not base else (f"from {_euros(base)}" if included is None else _euros(base))
            users = "unlimited" if plan["max_users"] is None else str(plan["max_users"])
        if plan["storage_per_user_gb"]:
            storage = f"{_storage(plan['storage_per_user_gb'])} per user"
        else:
            storage = _storage(plan["storage_gb"]) if plan["storage_gb"] else "your own"
        days = plan["support_business_days"]
        answers = f"{days} business day{'s' if days != 1 else ''}" if days else ("by contract" if base else "community")
        rows.append(f"| {plan['title']} | {price} | {users} | {storage} | {answers} |")
    trial, founding = catalog["trial"], catalog["discounts"]["founding"]
    extra = max(p["overage_cents_per_gb"] for p in catalog["plans"].values())
    rows += ["", f"VAT is added on top. Extra storage costs {_euros(extra)} per GB a month, only after you agree and set a "
             f"monthly maximum. A {trial['days']}-day {catalog['plans'][trial['plan']]['title']} trial "
             f"({trial['max_users']} users, {trial['storage_gb']} GB) needs no payment data. The first {founding['limit']} "
             f"paying customers get {founding['percent']}% off "
             + ", ".join(catalog["plans"][p]["title"] for p in founding["plans"]) + "."]
    return "\n".join(rows)


def _price_problems(root: Path, write: bool) -> list[str]:
    source = root / "python" / "av_core" / "plans.json"
    if not source.is_file():
        return []
    table = price_table(json.loads(source.read_text(encoding="utf-8")))
    problems = []
    for rel in _PRICE_PAGES:
        path = root / rel
        if not path.is_file():
            continue
        text = _read(path)
        updated, n = _PRICE_BLOCK.subn(lambda m: m.group(1) + table + "\n<!-- AV:PRICING_END -->", text)
        if n and updated != text:
            problems.append(f"{rel}: the price table differs from python/av_core/plans.json")
            if write:
                path.write_bytes(updated.encode("utf-8"))
    return problems


_GENERATED = re.compile(r"<!-- AV:(\w+)_START\b.*?<!-- AV:\1_END -->", re.S)
_TIMING = re.compile(r"\b(\d[\d,]*(?:\.\d+)?) ?ms\b")


def _old_number_problems(root: Path) -> list[str]:
    """Timings typed by hand into the README must still be in the committed capture, development/BENCHMARKS.md."""
    readme, capture = root / "README.md", root / "development" / "BENCHMARKS.md"
    if not readme.is_file() or not capture.is_file():
        return []
    measured = set(_TIMING.findall(_read(capture)))
    typed = _TIMING.findall(_GENERATED.sub("", _read(readme)))
    return [f"README.md: {value} ms is not in development/BENCHMARKS.md" for value in typed if value not in measured]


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
    stale += _price_problems(root, write=False)
    if write and stale:
        facts.sync(True)
        with contextlib.redirect_stdout(io.StringIO()):
            build.main([])
        _bench_mirror_problems(root, write=True)
        _price_problems(root, write=True)
    by_hand = _old_number_problems(root)  # a sentence is not rewritten automatically
    return {"stale": stale + by_hand, "changed": stale if write else []}


def refresh(request: contracts.SyncDocs, context) -> dict:
    try:
        root = find_root()
    except NotACheckout as exc:
        raise AVError("validation", str(exc)) from exc
    return sync(root, write=not request.check)
