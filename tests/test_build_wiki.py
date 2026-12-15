"""scripts/build_wiki.py: the wiki is generated from the repo's docs, with links that resolve."""
from __future__ import annotations

import importlib.util
import runpy
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "build_wiki.py"
spec = importlib.util.spec_from_file_location("build_wiki", SCRIPT)
wiki = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wiki)


@pytest.mark.parametrize("source,link,expected", [
    ("docs/guide/a.md", "[x](https://e.test/a)", "[x](https://e.test/a)"),
    ("docs/guide/a.md", "[x](#frag)", "[x](#frag)"),
    ("docs/guide/a.md", "![img](pic.png)", "![img](pic.png)"),
    ("docs/guide/a.md", "[x](../getting-started/install.md#cli)", "[x](Installation#cli)"),
    ("docs/guide/a.md", "[x](b.md)", f"[x]({wiki.SITE}/docs/guide/b/)"),
    ("docs/guide/a.md", "[x](../index.md)", f"[x]({wiki.SITE}/docs/)"),
    ("docs/guide/a.md", "[x](sub/index.md#s)", f"[x]({wiki.SITE}/docs/guide/sub/#s)"),
    ("docs/guide/a.md", "[x](../../src/README.md)", f"[x]({wiki.REPO_BLOB}/src/README.md)"),
])
def test_rewrite_links(source, link, expected):
    assert wiki.rewrite_links(link, source) == expected


def test_render_doc_drops_the_title_and_fact_markers(tmp_path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "p.md").write_bytes(b"# Old title\n\nThere are <!--fact:cli.commands-->5<!--/fact--> commands.\r\n")
    out = wiki.render_doc("P", "New title", "docs/p.md", tmp_path)
    assert out == "# New title\n\nThere are 5 commands.\n"


def test_build_writes_every_page_with_resolvable_links(tmp_path):
    names = wiki.build(tmp_path, version="v9.9.9")
    assert set(names) == {f"{n}.md" for n in [*wiki.PAGES, "Home", "FAQ", "Phase-Log", "Known-Problems", "_Sidebar", "_Footer"]}
    home = (tmp_path / "Home.md").read_text(encoding="utf-8")
    assert "v9.9.9" in home and "[Installation](Installation)" in home
    assert "Generated from v9.9.9" in (tmp_path / "_Footer.md").read_text(encoding="utf-8")
    assert "## v" in (tmp_path / "Phase-Log.md").read_text(encoding="utf-8")
    sidebar = (tmp_path / "_Sidebar.md").read_text(encoding="utf-8")
    for name in wiki.SIDEBAR_ORDER:
        assert f"({name})" in sidebar
    for page in tmp_path.glob("*.md"):
        assert b"\r\n" not in page.read_bytes()


def test_problems_page_lists_unfixed_entries(tmp_path):
    root = tmp_path / "repo"
    (root / "development").mkdir(parents=True)
    (root / "development" / "Probleme.md").write_bytes(
        b"---\n\n### 2. Fixed\n\n**Severity:** 3/10 \xc2\xb7 **Status:** \xf0\x9f\x9f\xa2 `fixed`\n\n---\n\n"
        b"### 1. Pending\n\n**Severity:** 3/10 \xc2\xb7 **Status:** \xf0\x9f\x9f\xa1 `partial`\n")
    text = wiki.render_problems(root)
    assert "## Not fully fixed" in text and "**#1** Pending" in text
    (root / "development" / "Probleme.md").write_bytes(
        b"---\n\n### 2. Fixed\n\n**Severity:** 3/10 \xc2\xb7 **Status:** \xf0\x9f\x9f\xa2 `fixed`\n")
    assert "Not fully fixed" not in wiki.render_problems(root)


def test_phase_log_handles_undated_and_summaryless_releases(tmp_path):
    root = tmp_path / "repo"
    (root / "development").mkdir(parents=True)
    (root / "development" / "CHANGELOG.md").write_bytes(
        "## v2.0.0 — 2026-01-01 · Phase 2\nSummary.\n\n### Added\n- **A**: b.\n\n## v0.x — Phases 1\n\n### Fixed\n- **C**: d.\n".encode())
    text = wiki.render_phase_log(root)
    assert "## v2.0.0 — 2026-01-01 · Phase 2" in text and "Summary." in text and "## v0.x · Phases 1" in text


def test_main_and_entry_point(tmp_path, capsys, monkeypatch):
    assert wiki.main(["--out", str(tmp_path / "a"), "--version", "v1"]) == 0
    assert "wrote" in capsys.readouterr().out
    monkeypatch.setattr("sys.argv", ["build_wiki.py", "--out", str(tmp_path / "b"), "--version", "v1"])
    with pytest.raises(SystemExit) as stop:
        runpy.run_path(str(SCRIPT), run_name="__main__")
    assert stop.value.code == 0 and (tmp_path / "b" / "Home.md").exists()
