"""scripts/build_docs.py: the generated pages are fresh, complete, and --check detects drift."""
import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def build_docs():
    spec = importlib.util.spec_from_file_location("build_docs", ROOT / "scripts" / "build_docs.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["build_docs"] = mod
    spec.loader.exec_module(mod)
    return mod


def test_generated_pages_are_fresh(build_docs):
    assert build_docs.main(["--check"]) == 0


def test_check_reports_a_stale_page_without_writing(build_docs, monkeypatch, tmp_path, capsys):
    page = tmp_path / "exit-codes.md"
    page.write_text("stale", encoding="utf-8")
    monkeypatch.setattr(build_docs, "expected_files", lambda: {page: "fresh"})
    monkeypatch.setattr(build_docs, "REFERENCE", tmp_path)
    monkeypatch.setattr(build_docs, "ROOT", tmp_path)
    assert build_docs.main(["--check"]) == 1
    assert page.read_text(encoding="utf-8") == "stale"
    assert "stale" in capsys.readouterr().err


def test_exit_code_page_lists_every_registered_code(build_docs):
    from av_cli import core

    page = build_docs.exit_codes_page()
    for name in core._EXIT_CODES:
        assert f"`{name}`" in page


def test_cli_page_covers_every_top_level_command(build_docs):
    from av_cli.main import cli

    page = build_docs.cli_page()
    for name in cli.list_commands(None):
        assert f"`av {name}`" in page


def test_http_page_has_every_operation(build_docs):
    from av_server.server import app

    page = build_docs.http_page()
    for path in app.openapi()["paths"]:
        assert f"`{path}`" in page


def test_every_published_schema_has_a_section(build_docs):
    page = build_docs.schemas_page()
    for p in (ROOT / "python" / "av_cli" / "schemas").glob("*.json"):
        assert f"`{p.name.removesuffix('.schema.json')}`" in page


def test_nav_block_lists_each_reference_page(build_docs):
    block = build_docs.nav_block()
    for _title, name in build_docs.REFERENCE_NAV:
        assert f"reference/{name}" in block and (ROOT / "docs" / "reference" / name).is_file()
