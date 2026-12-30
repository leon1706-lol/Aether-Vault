"""The weekly check of newer tool releases and changed public answers, without a network."""
from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import integrations_drift as drift  # noqa: E402


def test_the_newest_pinned_release_of_each_tool_counts(tmp_path):
    (tmp_path / "a.txt").write_text("mlflow==3.1.0 \\\n    --hash=x\nother==9.0\ndvc==3.60.1\n", encoding="utf-8")
    (tmp_path / "b.txt").write_text("mlflow==3.2.5 ; python_version < '3.11'\n", encoding="utf-8")
    assert drift.tested(tmp_path) == {"mlflow": "3.2.5", "dvc": "3.60.1"}
    assert "mlflow" in drift.tested()


def test_only_a_newer_minor_or_major_release_is_named():
    latest = {"a": "1.2.9", "b": "1.3.0", "c": "2.0"}

    def get(url):
        name = url.split("/")[-2]
        if name == "d":
            raise OSError("down")
        return {"info": {"version": latest[name]}}

    found = drift.releases({"a": "1.2.0", "b": "1.2.0", "c": "1.9", "d": "1"}, get)
    assert found == ["b: 1.3.0 is out, the tests use 1.2.0", "c: 2.0 is out, the tests use 1.9",
                     "d: could not ask PyPI (OSError)"]


@pytest.mark.parametrize("key, there", [("a.0.b", True), ("a.1.b", False), ("a.x", False), ("c", False), ("a.0.b.d", False)])
def test_a_field_is_found_through_lists_and_objects(key, there):
    assert drift.present({"a": [{"b": 1}]}, key) is there


def test_a_field_that_went_away_is_named():
    def get(url):
        if url == "gone":
            raise ValueError("no")
        return {"x": 1}

    found = drift.shapes([{"name": "one", "url": "u", "keys": ["x", "y"]}, {"name": "two", "url": "gone", "keys": []}], get)
    assert found == ["one: no longer there: y", "two: no answer (ValueError)"]


def test_the_shapes_file_names_fields_for_each_answer():
    interfaces = json.loads(drift.SHAPES.read_text(encoding="utf-8"))["interfaces"]
    assert interfaces and all(i["keys"] and i["url"].startswith("https://") for i in interfaces)


@pytest.mark.parametrize("newer, code", [("0.1", 0), ("999.0", 1)])
def test_the_exit_code_says_whether_something_differs(tmp_path, monkeypatch, capsys, newer, code):
    monkeypatch.setattr(drift, "shapes", lambda interfaces, get: [])
    out = tmp_path / "r.md"
    assert drift.main(["--out", str(out)], get=lambda url: {"info": {"version": newer}}) == code
    assert out.read_text(encoding="utf-8").strip() == capsys.readouterr().out.strip()


def test_fetch_reads_json(monkeypatch):
    monkeypatch.setattr(drift.urllib.request, "urlopen", lambda request, timeout: io.BytesIO(b'{"a": 1}'))
    assert drift.fetch("https://example.invalid") == {"a": 1}


def test_the_stated_server_versions_are_of_the_images_the_nightly_run_starts():
    """A new image digest needs its version stated again."""
    servers = json.loads(drift.SHAPES.read_text(encoding="utf-8"))["servers"]
    workflow = (drift.ROOT / ".github" / "workflows" / "integrations-nightly.yml").read_text(encoding="utf-8")
    assert servers and all(server["image"] in workflow and server["version"] for server in servers)
