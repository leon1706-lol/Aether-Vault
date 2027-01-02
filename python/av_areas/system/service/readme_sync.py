"""Keeps the numbers in the checkout's READMEs equal to what a test or benchmark run measured. Every function says
what it changed; the command prints it."""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

from av_engine.fsutil import atomic_write_text

_BENCH_BLOCK = re.compile(r"(<!-- AV:BENCH_TABLE_START -->\n).*?(\n<!-- AV:BENCH_TABLE_END -->)", re.S)


def rewrite_test_count_prose(text: str, total_str: str, file_count: int) -> str:
    """Applied to both README.md and tests/README.md — the same two hand-typed-count
    shapes appear in each, so both get resynced from the one real count."""
    updated, _n1 = re.subn(
        r"~?[\d,]+-test suite across \d+\+? files",
        f"{total_str}-test suite across {file_count} files",
        text, count=1,
    )
    updated, _n2 = re.subn(
        r"~?[\d,]+ tests across \d+\+? files",
        f"{total_str} tests across {file_count} files",
        updated, count=1,
    )
    return updated


def update_test_counts(source_root: Path, passed: int, failed: int) -> list[str]:
    """Keep the test-count prose in README.md and tests/README.md honest (module-table row,
    Test Suite paragraph, tests/README.md's first line), then refresh the computed docs facts.
    The badge is a CI-fed Shields endpoint and is never rewritten here. Only called after a
    full, unfiltered `av test` run, or a subset would overwrite the counts with a small total."""
    total = passed + failed
    said: list[str] = []
    if total == 0:
        return said  # parse failed or nothing collected -- leave the numbers alone
    readme_path = source_root / "README.md"
    if not readme_path.is_file():
        return said
    text = readme_path.read_text(encoding="utf-8")
    updated = text

    # File count is counted directly off disk, not parsed from pytest's summary (which
    # reports test counts, not file counts).
    tests_dir = source_root / "tests"
    file_count = sum(1 for _ in tests_dir.glob("test_*.py")) if tests_dir.is_dir() else 0
    total_str = f"{total:,}"
    if file_count:
        updated = rewrite_test_count_prose(updated, total_str, file_count)

    if updated != text:
        atomic_write_text(readme_path, updated)
        said.append(f"Updated README.md test counts: {total:,} tests, {file_count} files")

    tests_readme_path = tests_dir / "README.md"
    if file_count and tests_readme_path.is_file():
        tr_text = tests_readme_path.read_text(encoding="utf-8")
        tr_updated = rewrite_test_count_prose(tr_text, total_str, file_count)
        if tr_updated != tr_text:
            atomic_write_text(tests_readme_path, tr_updated)
            said.append(f"Updated tests/README.md test counts: {total_str} tests across {file_count} files")

    facts_script = source_root / "scripts" / "docs_facts.py"
    if facts_script.is_file():
        subprocess.run([sys.executable, str(facts_script), "--write"], cwd=source_root, capture_output=True, timeout=120)
    return said


def sync_perf_ratio(source_root: Path, results: list) -> list[str]:
    """Keeps README.md's "~Nx slower/faster than Git LFS" mention in sync with the No-Op
    status/add benchmark's own just-captured numbers, which drifted before since nothing
    re-derived README's hand-typed ratio from a real run. Only called with `--markdown`,
    and only rewrites when the noop benchmark actually ran with a real Git LFS number.

    Looks the row up by its operation label prefix ("re-add unchanged") rather than a
    positional `rows[0]` -- the same class of bug the benchmark probe-index fix
    (speedcheck.probe_ms) addresses, now that this benchmark has more than one row (WS0.4
    added an explicit `status` row alongside it). Handles both directions: if av's own
    speed work has flipped the ratio, the README sentence flips from "slower" to "faster"
    instead of silently keeping stale wording. The whole Benchmark Comparison table is
    rewritten separately by `sync_benchmark_tables` from the same capture."""
    noop = next((r for r in results if r.name == "noop_status_speed"), None)
    if noop is None or not noop.rows:
        return []
    row = next((r for r in noop.rows if r.operation.startswith("re-add")), None)
    if row is None:
        return []
    av_value, lfs_value = row.values.get("av"), row.values.get("git-lfs")
    if not av_value or not lfs_value:
        return []
    readme_path = source_root / "README.md"
    if not readme_path.is_file():
        return []
    text = readme_path.read_text(encoding="utf-8")
    if av_value <= lfs_value:
        ratio = lfs_value / av_value
        phrase = f"~{ratio:.0f}x faster than Git LFS"
    else:
        ratio = av_value / lfs_value
        phrase = f"~{ratio:.0f}x slower than Git LFS"
    # Only the lines that describe THIS benchmark (the comparison-table row and the
    # Known Limitations bullet). A bare subn over the whole file used to rewrite every
    # "~Nx faster/slower than Git LFS" -- the Cold Clone row included -- with the no-op
    # ratio (real bug, V1.6.3).
    pattern = re.compile(r"~[\d.]+x (?:slower|faster) than Git LFS")
    lines = text.split("\n")
    n = 0
    for i, line in enumerate(lines):
        if "No-Op" in line or "no-op status/add" in line or "Perf #4" in line:
            lines[i], k = pattern.subn(phrase, line)
            n += k
    updated = "\n".join(lines)
    if n and updated != text:
        atomic_write_text(readme_path, updated)
        return [f"Updated README.md perf ratio: {phrase} (no-op status/add)"]
    return []


def sync_benchmark_tables(source_root: Path, results: list) -> list[str]:
    """Rewrites every marked benchmark table (README.md, docs/testing/benchmarks.md) from one
    full capture, so the published comparison is derived from measured numbers, not typed."""
    from benchmarks.tool_runner import render_comparison_table

    table = render_comparison_table(results)
    said: list[str] = []
    for rel in ("README.md", "docs/testing/benchmarks.md"):
        path = source_root / rel
        if not path.is_file():
            continue
        text = path.read_bytes().decode("utf-8").replace("\r\n", "\n")
        updated, n = _BENCH_BLOCK.subn(lambda m: m.group(1) + table + m.group(2), text)
        if n and updated != text:
            path.write_bytes(updated.encode("utf-8"))
            said.append(f"Updated {rel} benchmark table")
    return said
