"""`<!--fact:NAME-->` markers in the docs match computed values (scripts/docs_facts.py)."""
from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _mod():
    spec = importlib.util.spec_from_file_location("docs_facts", ROOT / "scripts" / "docs_facts.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_every_fact_in_the_docs_is_current():
    assert _mod().sync(write=False) == []


def test_facts_are_computable_and_plausible():
    facts = _mod().compute()
    assert int(facts["tests.files"]) > 100 and int(facts["cli.commands"]) > 100
    assert int(facts["formal.specs"]) >= 30 and int(facts["formal.theorems"]) > 250
    assert facts["migrations.head"].isdigit() and int(facts["exit_codes.count"]) >= 12
    assert int(facts["benchmarks.count"]) == 9
    from av_engine import editions

    assert int(facts["editions.lite_commands"]) == len(editions.LITE_COMMANDS) > 30


def test_a_stale_fact_is_reported(tmp_path, monkeypatch):
    mod = _mod()
    doc = tmp_path / "x.md"
    doc.write_text("<!--fact:tests.files-->0<!--/fact-->", encoding="utf-8")
    monkeypatch.setattr(mod, "doc_files", lambda: [doc])
    monkeypatch.setattr(mod, "compute", lambda: {"tests.files": "7"})
    assert "tests.files" in mod.sync(write=False)[0]
    mod.sync(write=True)
    assert mod.sync(write=False) == []
