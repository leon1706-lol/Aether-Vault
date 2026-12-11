"""Guards that the benchmark displays stay in step with the real benchmarks. README.md's
"Benchmark Comparison" table (and the one in docs/testing/benchmarks.md) sits between
`AV:BENCH_TABLE` markers and is rewritten from every full `av benchmark --markdown` capture
(`render_comparison_table`), so this test only checks the markers exist and that a benchmark
added or removed on one side is noticed: the row count must equal `benchmarks/bench_*.py`, and
development/BENCHMARKS.md must have one section per benchmark.
"""
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
STALE_MARKERS = ("capture pending", "tbd", "coming soon", "not yet captured", "todo")


def _real_benchmark_count() -> int:
    return len(list((REPO_ROOT / "benchmarks").glob("bench_*.py")))


def _readme_benchmark_table_rows() -> list[str]:
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    match = re.search(
        r"<!-- AV:BENCH_TABLE_START -->\n.*?\n\|---\|---\|---\|---\|\n(.*?)\n<!-- AV:BENCH_TABLE_END -->", readme, re.DOTALL
    )
    assert match, "README.md's 'Benchmark Comparison' table not found, or its shape changed"
    return [line for line in match.group(1).splitlines() if line.strip()]


def _benchmarks_md_sections() -> list[str]:
    text = (REPO_ROOT / "development" / "BENCHMARKS.md").read_text(encoding="utf-8")
    skip = {"Reference machine", "Legend", "Claim status", "Methodology notes (resolved open questions)"}
    return [
        h.strip() for h in re.findall(r"^## (.+)$", text, re.MULTILINE)
        if h.strip() not in skip and not h.strip().startswith("Perf history trend")
    ]


def test_readme_benchmark_table_row_count_matches_the_real_benchmark_count():
    rows = _readme_benchmark_table_rows()
    assert len(rows) == _real_benchmark_count(), (
        f"README.md lists {len(rows)} benchmark row(s) but benchmarks/bench_*.py has "
        f"{_real_benchmark_count()} — a benchmark was added/removed on only one side."
    )


def test_readme_benchmark_table_has_no_unfilled_placeholder():
    for row in _readme_benchmark_table_rows():
        lowered = row.lower()
        for marker in STALE_MARKERS:
            assert marker not in lowered, f"README benchmark row still says {marker!r}: {row}"


def test_benchmarks_md_section_count_matches_the_real_benchmark_count():
    sections = _benchmarks_md_sections()
    assert len(sections) == _real_benchmark_count(), (
        f"development/BENCHMARKS.md has {len(sections)} benchmark section(s) but "
        f"benchmarks/bench_*.py has {_real_benchmark_count()} — regenerate via "
        "`av benchmark --markdown development/BENCHMARKS.md`."
    )


def test_benchmarks_readme_numbered_list_matches_the_real_benchmark_count():
    text = (REPO_ROOT / "benchmarks" / "README.md").read_text(encoding="utf-8")
    numbered = re.findall(r"^- `bench_\w+\.py` - #\d+ ", text, re.MULTILINE)
    assert len(numbered) == _real_benchmark_count(), (
        f"benchmarks/README.md's numbered list has {len(numbered)} entries but "
        f"benchmarks/bench_*.py has {_real_benchmark_count()}."
    )
