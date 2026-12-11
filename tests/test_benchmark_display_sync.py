"""The README / docs benchmark tables are derived from a capture, never hand-typed."""
from __future__ import annotations

from benchmarks.tool_runner import BenchmarkResult, Row, render_comparison_table


def _results():
    order = ["av", "git-lfs", "dvc"]
    return [
        BenchmarkResult("hashing", "Hashing", "", order, [Row("10MB", {"av": 8.0, "git-lfs": 260.0, "dvc": None}, {}),
                                                            Row("200MB", {"av": 160.0, "git-lfs": 1040.0, "dvc": None}, {})]),
        BenchmarkResult("noop", "No-op", "", order, [Row("re-add", {"av": 120.0, "git-lfs": 18.0, "dvc": None}, {})]),
        BenchmarkResult("storage", "Storage", "", order, [Row("6 commits", {"av": 47e6, "git-lfs": 126e6, "dvc": None}, {}, unit="bytes")],
                        claim_scope="efficiency"),
        BenchmarkResult("gc", "GC", "", order, [Row("20 objects", {"av": 350.0, "git-lfs": None, "dvc": None}, {})], claim_scope="internal"),
    ]


def test_table_is_derived_from_the_numbers():
    table = render_comparison_table(_results())
    assert "faster than Git LFS" in table.splitlines()[2]
    assert "slower than Git LFS" in table.splitlines()[3] and "1 BAD" in table.splitlines()[3]
    assert "**63% smaller** than Git LFS" in table
    assert "Aether-only" in table.splitlines()[5]


def test_flipping_a_number_flips_the_wording():
    results = _results()
    results[1].rows[0].values["av"] = 9.0
    assert "faster than Git LFS" in render_comparison_table(results).splitlines()[3]


def test_sync_rewrites_only_the_marked_block(tmp_path, monkeypatch):
    from python.av_cli import cmd_devtools, main

    (tmp_path / "docs" / "testing").mkdir(parents=True)
    text = "intro\n<!-- AV:BENCH_TABLE_START -->\nOLD\n<!-- AV:BENCH_TABLE_END -->\noutro\n"
    (tmp_path / "README.md").write_bytes(text.encode())
    (tmp_path / "docs" / "testing" / "benchmarks.md").write_bytes(text.encode())
    monkeypatch.setattr(main, "_find_source_root", lambda: tmp_path)
    cmd_devtools._sync_benchmark_displays(_results())
    for rel in ("README.md", "docs/testing/benchmarks.md"):
        out = (tmp_path / rel).read_text(encoding="utf-8")
        assert out.startswith("intro\n") and out.endswith("outro\n") and "OLD" not in out
        assert "| 1 | Hashing |" in out


def test_a_zero_competitor_number_is_not_a_baseline():
    result = BenchmarkResult("c", "Commit", "", ["av", "git-lfs", "mlflow"],
                             [Row("add", {"av": 600.0, "git-lfs": 300.0, "mlflow": 0.0}, {})])
    assert "slower than Git LFS" in render_comparison_table([result])


def test_unique_capability_is_not_hidden_by_a_slower_ordinary_row():
    result = BenchmarkResult("p", "Partial", "", ["av", "git-lfs", "mlflow"], [
        Row("single layer", {"av": 325.0, "git-lfs": None, "mlflow": None}, {}, claim_scope="unique"),
        Row("whole", {"av": 345.0, "git-lfs": 307.0, "mlflow": 27.5}, {}),
    ])
    line = render_comparison_table([result]).splitlines()[-1]
    assert "slower than MLflow" in line and "unique capability (325 ms)" in line


def test_benchmarks_use_the_av_of_the_running_interpreter(tmp_path, monkeypatch):
    import sys

    from benchmarks import tool_runner

    fake = tmp_path / "python.exe"
    fake.write_bytes(b"")
    (tmp_path / "av.exe").write_bytes(b"")
    monkeypatch.setattr(sys, "executable", str(fake))
    monkeypatch.setattr(tool_runner.shutil, "which", lambda name: "C:/stale/av.exe")
    assert tool_runner.av_executable() == str(tmp_path / "av.exe")
    (tmp_path / "av.exe").unlink()
    assert tool_runner.av_executable() == "C:/stale/av.exe"
