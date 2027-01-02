"""What a plan recommends, how sure each conversion is, whether data travels encrypted and giving refs other names."""
from __future__ import annotations

import pytest
from av_plugin_sdk.mapping import Field

from av_integrations.migration import advice, engine, explain, plan as plans
from av_integrations.migration.state import MigrationError


@pytest.mark.parametrize("address, answer", [
    ("C:\\projects\\a", None), ("/home/a", None), ("file:///a", None), ("http://localhost:5000", None),
    ("http://example.invalid", False), ("git://example.invalid/a", False), ("https://example.invalid", True),
    ("s3://bucket/x", True), ("ssh://git@example.invalid/a", True)])
def test_whether_it_travels_encrypted(address, answer):
    assert advice.travels(address) is answer


def test_the_data_path_names_the_sign_in_address():
    steps = advice.data_path("https://example.invalid", "http://mlflow.example.invalid")
    assert [s["encrypted"] for s in steps] == [True, False, None]


@pytest.mark.parametrize("revisions, size, mode", [(1, 5, "snapshot"), (9, 5, "history"), (9, 10 ** 12, "hybrid")])
def test_the_recommended_mode(revisions, size, mode):
    assert advice.recommend(revisions, size)["mode"] == mode


def test_confidence_is_a_word_per_field():
    mapping = (Field("a", "x"), Field("b", "y", "source-metadata"), Field("c", "z", "lossy", "counted only"),
               Field("d", kind="not-mapped"))
    found = advice.confidence(mapping, "full")
    assert [f["confidence"] for f in found] == ["exact", "likely", "exact", "uncertain"]
    assert found[3]["why"] == "counted only"
    assert advice.confidence((), "sample")[0]["confidence"] == "likely"


def test_requests_and_traffic_are_counted_only_over_a_network():
    class Source:
        MAPPING = (Field("d", kind="not-mapped"),)

    plan = {"source": {"location": "https://x.invalid"}, "revisions": 3, "bytes": 70, "options": {"verify": "full"},
            "adapter": {"name": "x"}}
    there = advice.build(Source(), plan, 4)
    assert (there["requests"], there["network_bytes"], there["not_taken"]) == (7, 70, ["d"])
    assert "by its author" in there["adapter"]
    here = advice.build(Source(), {**plan, "source": {"location": "/a"}}, 4)
    assert here["requests"] == here["network_bytes"] == 0
    assert here["downtime"].startswith("none") and "read access" in here["needs"][0]


def test_a_plan_carries_advice_and_the_advice_is_not_part_of_its_id(tmp_path):
    (tmp_path / "a.txt").write_text("a", encoding="utf-8")
    plan = engine.make_plan(str(tmp_path))
    assert plan["encrypted"] and plan["advice"]["mode"] == "snapshot"
    assert plans.digest({**plan, "advice": {}}) == plan["hash"]
    plans.validate(plan)


@pytest.mark.parametrize("value", [{"main": "x"}, {"heads/main": "not ok"}, {"notes/a": "b"}])
def test_a_rename_that_cannot_be_is_refused(value):
    with pytest.raises(MigrationError, match="--rename"):
        plans.options(rename=value)


def test_a_renamed_branch_arrives_under_its_new_name(tmp_path, monkeypatch):
    source = tmp_path / "source"
    source.mkdir()
    (source / "a.txt").write_text("a", encoding="utf-8")
    into = tmp_path / "into"
    plan = engine.make_plan(str(source), chosen=plans.options(rename={"heads/main": "from-folder"}))
    assert all(c["kind"] != "exists" for c in explain.conflicts(into, plan))
    engine.prepare(into, plan)
    report = engine.run(into, plan["id"])
    assert "from-folder" in str(report["refs"]) and (into / ".av" / "refs" / "heads" / "from-folder").is_file()


def test_a_person_is_asked_for_each_name(tmp_path, monkeypatch):
    from click.testing import CliRunner

    from av_areas.integrations.command import migrate_run as cmd_migrate_run
    from av_cli.main import cli

    source = tmp_path / "source"
    source.mkdir()
    (source / "a.txt").write_text("a", encoding="utf-8")
    into = tmp_path / "into"
    assert CliRunner().invoke(cli, ["migrate", str(source), "--into", str(into), "--yes"]).exit_code == 0
    command = cli.commands["migrate"].commands["guided"]
    monkeypatch.setitem(command.callback.__globals__, "_at_terminal", lambda: True)
    (source / "a.txt").write_text("b", encoding="utf-8")
    done = CliRunner().invoke(cli, ["migrate", str(source), "--into", str(into)], input="second\ny\n")
    assert done.exit_code == 0, done.output
    assert "already exists here" in done.output and "recommended: --snapshot" in done.output
    assert (into / ".av" / "refs" / "heads" / "second").is_file()
    assert cmd_migrate_run._describe(
                                     {"id": "m", "source": {"platform": "p", "location": "l"}, "revisions": 1,
                                      "files": 1, "bytes": 1, "refs": [], "left_out": [], "warnings": [],
                                      "advice": {"mode": "history", "why": "w", "adapter": "a", "network_bytes": 2,
                                                 "requests": 3, "confidence": [], "not_taken": ["x"],
                                                 "needs": ["read access"], "downtime": "none"},
                                      "data_path": [{"where": "http://h", "encrypted": False}]}).count("not ") == 2


def test_the_report_says_what_happened_to_the_working_files(tmp_path):
    from av_integrations.migration import report as reports
    from av_integrations.migration.state import State

    (tmp_path / "s").mkdir()
    (tmp_path / "s" / "a.txt").write_text("a", encoding="utf-8")
    plan = engine.make_plan(str(tmp_path / "s"))
    engine.prepare(tmp_path / "into", plan)
    engine.run(tmp_path / "into", plan["id"])
    text = reports.markdown(reports.build(State(tmp_path / "into", plan["id"])))
    assert "working files were deleted" in text
    assert not (State(tmp_path / "into", plan["id"]).folder / "files").exists()


def test_a_licence_that_may_forbid_copying_is_named_and_an_open_one_is_not():
    from av_integrations.migration.plan import licence_warnings

    found = licence_warnings(["apache-2.0", "", None, "Proprietary", "cc-by-nd-4.0", "other", "MIT", "Proprietary"])
    assert [w["item"] for w in found] == ["Proprietary", "cc-by-nd-4.0", "other"]
    assert all(w["code"] == "licence" and "may forbid" in w["message"] for w in found)
