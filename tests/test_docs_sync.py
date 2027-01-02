"""`av docs sync`: root discovery, the stale/refresh logic against a fake checkout, and the CLI contract."""
import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from python.av_areas.system.service import docs_sync
from python.av_cli.main import cli

FACTS = """
from pathlib import Path
_MARK = Path(__file__).parent / "facts.stale"
def sync(write):
    if write:
        _MARK.unlink(missing_ok=True)
        return []
    return ["README.md: tests.files is '1', should be '2'"] if _MARK.exists() else []
"""
BUILD = """
import sys
from pathlib import Path
_MARK = Path(__file__).parent / "build.stale"
def main(argv=None):
    if argv == ["--check"]:
        if _MARK.exists():
            print("docs/reference/cli.md is missing or stale", file=sys.stderr)
            return 1
        return 0
    _MARK.unlink(missing_ok=True)
    print("docs ready")
    return 0
"""
TABLE = "<!-- AV:BENCH_TABLE_START -->\n| a | b |\n<!-- AV:BENCH_TABLE_END -->"


@pytest.fixture()
def checkout(tmp_path):
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "docs_facts.py").write_text(FACTS, encoding="utf-8")
    (tmp_path / "scripts" / "build_docs.py").write_text(BUILD, encoding="utf-8")
    (tmp_path / "mkdocs.yml").write_text("site_name: x\n", encoding="utf-8")
    return tmp_path


def test_find_root_walks_up_and_refuses_a_plain_directory(checkout, tmp_path_factory):
    nested = checkout / "a" / "b"
    nested.mkdir(parents=True)
    assert docs_sync.find_root(nested) == checkout.resolve()
    with pytest.raises(docs_sync.NotACheckout):
        docs_sync.find_root(tmp_path_factory.mktemp("plain"))


def test_a_current_checkout_reports_nothing(checkout):
    assert docs_sync.sync(checkout, write=False) == {"stale": [], "changed": []}


def test_stale_values_are_reported_without_writing_and_fixed_with_write(checkout):
    (checkout / "scripts" / "facts.stale").write_text("x")
    (checkout / "scripts" / "build.stale").write_text("x")
    checked = docs_sync.sync(checkout, write=False)
    assert len(checked["stale"]) == 2 and checked["changed"] == []
    assert (checkout / "scripts" / "facts.stale").exists()
    fixed = docs_sync.sync(checkout, write=True)
    assert fixed["changed"] == fixed["stale"] and len(fixed["stale"]) == 2
    assert docs_sync.sync(checkout, write=False)["stale"] == []


def test_the_benchmark_table_mirror_follows_the_readme(checkout):
    (checkout / "README.md").write_bytes(f"intro\n{TABLE}\n".encode())
    (checkout / "docs" / "testing").mkdir(parents=True)
    mirror = checkout / "docs" / "testing" / "benchmarks.md"
    mirror.write_bytes(b"x\n<!-- AV:BENCH_TABLE_START -->\n| old |\n<!-- AV:BENCH_TABLE_END -->\n")
    assert docs_sync.sync(checkout, write=False)["stale"] == ["docs/testing/benchmarks.md: the benchmark table differs from README.md's"]
    assert b"| old |" in mirror.read_bytes()
    docs_sync.sync(checkout, write=True)
    assert b"| a | b |" in mirror.read_bytes() and b"| old |" not in mirror.read_bytes()
    assert docs_sync.sync(checkout, write=False)["stale"] == []


def test_mirror_edge_cases_are_quiet(checkout):
    assert docs_sync._bench_mirror_problems(checkout, write=False) == []  # no README
    (checkout / "README.md").write_bytes(b"no table here\n")
    assert docs_sync._bench_mirror_problems(checkout, write=False) == []  # README without markers
    (checkout / "README.md").write_bytes(TABLE.encode())
    assert docs_sync._bench_mirror_problems(checkout, write=False) == []  # mirror page absent
    (checkout / "docs" / "testing").mkdir(parents=True)
    (checkout / "docs" / "testing" / "benchmarks.md").write_bytes(b"no markers\n")
    assert docs_sync._bench_mirror_problems(checkout, write=False) == []  # mirror without markers


def _run(args, cwd, monkeypatch):
    monkeypatch.chdir(cwd)
    return CliRunner().invoke(cli, ["--output", "json", "docs", *args], catch_exceptions=False)


def test_cli_outside_a_checkout_fails_with_validation(tmp_path, monkeypatch):
    result = _run(["sync"], tmp_path, monkeypatch)
    assert result.exit_code == 15 and json.loads(result.output)["error"]["code"] == "validation"


def test_cli_check_fails_on_stale_and_passes_when_current(checkout, monkeypatch):
    (checkout / "scripts" / "facts.stale").write_text("x")
    stale = _run(["sync", "--check"], checkout, monkeypatch)
    assert stale.exit_code == 15 and "stale" in json.loads(stale.output)["error"]["message"]
    assert (checkout / "scripts" / "facts.stale").exists()
    refreshed = _run(["sync"], checkout, monkeypatch)
    body = json.loads(refreshed.output)
    assert refreshed.exit_code == 0 and body["ok"] and len(body["data"]["changed"]) == 1
    assert _run(["sync", "--check"], checkout, monkeypatch).exit_code == 0


def test_cli_text_mode_messages(checkout, monkeypatch):
    monkeypatch.chdir(checkout)
    runner = CliRunner()
    assert "Docs are current." in runner.invoke(cli, ["docs", "sync"]).output
    (checkout / "scripts" / "facts.stale").write_text("x")
    failed = runner.invoke(cli, ["docs", "sync", "--check"])
    assert failed.exit_code == 15 and "tests.files" in failed.output
    done = runner.invoke(cli, ["docs", "sync"])
    assert done.exit_code == 0 and "Refreshed 1 stale doc value(s)" in done.output


def test_a_hand_typed_timing_must_still_be_in_the_capture(tmp_path):
    assert docs_sync._old_number_problems(tmp_path) == []
    (tmp_path / "development").mkdir()
    (tmp_path / "development" / "BENCHMARKS.md").write_text("| fetch | 28.9 ms | 1,619.9 ms |", encoding="utf-8")
    (tmp_path / "README.md").write_text(
        "fetch takes 28.9 ms, clone 1,619.9 ms, once 40 ms\n<!-- AV:BENCH_TABLE_START -->\n7 ms\n<!-- AV:BENCH_TABLE_END -->\n",
        encoding="utf-8")
    assert docs_sync._old_number_problems(tmp_path) == ["README.md: 40 ms is not in development/BENCHMARKS.md"]


def test_the_price_table_follows_the_catalog(tmp_path):
    catalog = (Path(__file__).resolve().parents[1] / "python" / "av_core" / "plans.json").read_text(encoding="utf-8")
    table = docs_sync.price_table(json.loads(catalog))
    assert "| Pro | €8 |" in table and "€15 per user" in table and "from €2,990" in table and "€0.03 per GB" in table
    assert docs_sync._price_problems(tmp_path, True) == []
    (tmp_path / "python" / "av_core").mkdir(parents=True)
    (tmp_path / "python" / "av_core" / "plans.json").write_text(catalog, encoding="utf-8")
    page = tmp_path / "README.md"
    page.write_text("a\n<!-- AV:PRICING_START -->\nold\n<!-- AV:PRICING_END -->\nb\n", encoding="utf-8")
    assert docs_sync._price_problems(tmp_path, False) and "old" in page.read_text(encoding="utf-8")
    assert docs_sync._price_problems(tmp_path, True)
    assert table in page.read_text(encoding="utf-8") and docs_sync._price_problems(tmp_path, True) == []
