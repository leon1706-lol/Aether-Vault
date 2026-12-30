"""What a real run writes matches the published schemas."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from av_integrations.migration import engine, plan, state
from av_integrations.migration.manifest import Manifest
from av_plugin_sdk import certificate as checker
from av_plugin_sdk import manifest as plugin_manifest

sys.path.append(str(Path(__file__).parent))
import test_engine  # noqa: E402
from fake_source import revision  # noqa: E402

AT, fake = test_engine.AT, test_engine.fake
SCHEMAS = Path(__file__).resolve().parents[2] / "python" / "av_cli" / "schemas"


def check(name: str, document) -> None:
    jsonschema = pytest.importorskip("jsonschema")
    jsonschema.validate(document, json.loads((SCHEMAS / f"{name}.schema.json").read_text(encoding="utf-8")))


def test_plan_report_and_log_match_their_schemas(fake, tmp_path, monkeypatch):
    monkeypatch.setenv("AV_AUTHOR", "Ada")
    fake.history = [revision("one", {"a.txt": b"mail ada@example.org\n", "x.remote": b"http://far"},
                             refs=("heads/main",))]
    made = engine.make_plan(AT, "fake", plan.options())
    check("migration-plan-1.0", made)
    engine.prepare(tmp_path, made)
    report = engine.run(tmp_path, made["id"])
    check("migration-report-1.0", report)
    lines = (state.State(tmp_path, made["id"]).folder / "log.ndjson").read_text(encoding="utf-8").splitlines()
    assert lines
    for line in lines:
        check("migration-event-1.0", json.loads(line))
    jsonschema = pytest.importorskip("jsonschema")
    with pytest.raises(jsonschema.ValidationError):
        check("migration-report-1.0", {**report, "health": {"score": 101, "open": 0, "parts": {}}})


#: files av 1.16 wrote; they stay as they are, so that a later version proves it still reads them
OLD = Path(__file__).parent / "fixtures" / "1.16"


def old(name):
    return json.loads((OLD / name).read_text(encoding="utf-8"))


def test_the_files_of_1_16_are_still_read():
    for name, schema in (("plan.json", "plan"), ("report.json", "report"), ("manifest.json", "manifest"),
                         ("certificate.json", "certificate")):
        check(f"migration-{schema}-1.0", old(name))
    lines = (OLD / "log.ndjson").read_text(encoding="utf-8").splitlines()
    assert lines
    for line in lines:
        check("migration-event-1.0", json.loads(line))
    record = old("manifest.json")
    assert Manifest.from_record(record).plain_root() == record["plain_root"]
    assert checker.check(old("certificate.json")) == []
    assert plan.digest(old("plan.json")) == old("plan.json")["hash"]
    assert plugin_manifest.load(OLD / "plugin.json").id == old("plugin.json")["id"]


def test_a_plan_says_when_the_source_announced_an_end(fake, monkeypatch):
    from av_integrations.core import http

    fake.history = [revision("one", {"a": b"1"}, refs=("heads/main",))]
    plain = fake.inspect

    def announced(self, location, scope):
        http._note_retiring("tool.example", {"Sunset": "soon"})
        return plain(self, location, scope)

    monkeypatch.setattr(fake, "inspect", announced)
    made = engine.make_plan(AT, "fake", plan.options())
    assert [w["code"] for w in made["warnings"] if w.get("item") == "tool.example"] == ["deprecated"]
