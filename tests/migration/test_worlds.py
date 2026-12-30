"""Each generated world is moved end to end and gets the certificate it should get."""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest

from av_integrations.migration import engine
from av_integrations.migration.state import State
from av_plugin_sdk import certificate as checker

sys.path.append(str(Path(__file__).parent))
import worlds  # noqa: E402

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")


def move(source: Path, into: Path, **options):
    plan = engine.make_plan(str(source))
    engine.prepare(into, plan)
    report = engine.run(into, plan["id"], **options)
    return plan, report


def certificate(into: Path, plan) -> dict:
    document = json.loads((State(into, plan["id"]).folder / "certificate.json").read_text(encoding="utf-8"))
    assert checker.check(document) == []
    return document["body"]


def test_the_lab(tmp_path):
    plan, report = move(worlds.lab(tmp_path / "lab"), tmp_path / "into")
    body = certificate(tmp_path / "into", plan)
    assert report["state"] == "finalised" and plan["source"]["platform"] == "project"
    # run records have no second way to be read, and the certificate says so
    assert body["exceptions"] == [{"reason": "checked against the same interface as the copy"}] and body["open"] == []
    assert body["verification"]["done"] == body["verification"]["total"] and len(report["links"]["runs"]) == 1 and report["links"]["unlinked_runs"] == 2
    assert report["links"]["saved_bytes"] >= len(b"weights-1")


@pytest.mark.skipif(shutil.which("git-lfs") is None, reason="needs git-lfs")
def test_the_vision_team_with_a_lost_image(tmp_path):
    source = worlds.vision(tmp_path / "vision")
    plan, report = move(source, tmp_path / "into")
    assert report["state"] != "finalised" and report["counts"]["failed"] == 1, "nothing is called done"
    assert not (State(tmp_path / "into", plan["id"]).folder / "certificate.json").exists()
    report = engine.run(tmp_path / "into", plan["id"], accept_failed=("data/*",))
    body = certificate(tmp_path / "into", plan)
    assert report["state"] == "finalised" and body["result"] == "complete_with_exceptions"
    assert [p["reason"] for p in report["open"]] and "data/a.img" in {p["path"] for p in report["open"]}


def test_the_language_team_and_its_key(tmp_path):
    source = worlds.language(tmp_path / "llm")
    plan, report = move(source, tmp_path / "into")
    assert report["state"] != "finalised" and [f["path"] for f in report["secrets"]] == ["config.ini"]
    report = engine.run(tmp_path / "into", plan["id"], on_secret="exclude")
    body = certificate(tmp_path / "into", plan)
    assert body["result"] == "complete_with_exceptions" and report["counts"]["preserved"] == 4
    objects = list((tmp_path / "into" / ".av" / "objects").rglob("*"))
    assert sum(p.is_file() and p.stat().st_size >= 20_000 for p in objects) == 1, "three copies are stored once"


def test_the_company_with_fifty_projects(tmp_path):
    results = []
    for number, source in enumerate(worlds.company(tmp_path / "company")):
        plan, report = move(source, tmp_path / "into" / f"{number:02}")
        results.append((report["state"], certificate(tmp_path / "into" / f"{number:02}", plan)["result"]))
    assert results == [("finalised", "complete")] * 50
