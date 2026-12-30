"""The expected result of migrating each adapter's sample project, kept in `golden/<adapter>.json`.

A conformance class that also inherits `Golden` gets `test_the_golden_project`: the sample is moved with the real engine and compared with the
stored result (state, counts, branches, messages, paths and content hashes). `AV_UPDATE_GOLDEN=1` rewrites the files and
runs each sample twice, `AV_UPDATE_GOLDEN=merge` then compares with a new process; a value that differs between runs (a
time, an id, a port) is stored as "*". Read the
difference before keeping it."""
from __future__ import annotations

import glob
import json
import os
import re
from pathlib import Path
from typing import Any

import pytest

from av_integrations import adapters
from av_integrations.migration import engine
from av_integrations.migration.state import State
from av_plugin_sdk.context import Context

GOLDEN = Path(__file__).parent / "golden"
_BUILT = (".parquet", ".avro")  # the sample's writer library decides these bytes; the run itself verifies them
_VARIES = re.compile(r"\b[0-9a-f]{8}-[0-9a-f-]{27}\b|\b[0-9a-f]{32,64}\b|127\.0\.0\.1[:_-]\d+|\d{10,}")


def _name(source: Any) -> str:
    return next(name for name, kind in sorted(adapters.SOURCES.items()) if type(source) is kind)


def _result(case: Any, into: Path, patch: pytest.MonkeyPatch) -> tuple[str, dict[str, Any]]:
    source = case.source()
    name = _name(source)
    source.close()
    real = adapters.create

    def made(_name: str, context: Context | None = None) -> Any:
        with patch.context() as back:  # a sample that builds through `create` itself gets the real one
            back.setattr(adapters, "create", real)
            return case.make_source(context or Context(adapter=_name))

    with patch.context() as inside:
        inside.setattr(adapters, "create", made)
        plan = engine.make_plan(case.location(), name)
        engine.prepare(into, plan)
        report = engine.run(into, plan["id"], on_secret="import")
        if report["open"]:  # a sample with an item that cannot be had: accept it, so that the branches are made
            names = tuple(glob.escape(item["path"]) for item in report["open"])
            report = engine.run(into, plan["id"], on_secret="import", accept_failed=names)
    refs: dict[str, list] = {}
    for ref in sorted(State(into, plan["id"]).get("refs", {}).values()):
        commit = (into / ".av" / ref).read_text(encoding="utf-8").strip()
        history = []
        while commit:
            found = json.loads((into / ".av" / "commits" / f"{commit}.json").read_text(encoding="utf-8"))
            history.append({"message": _VARIES.sub("*", found["message"]),
                            "files": sorted([_VARIES.sub("*", p), "*" if p.endswith(_BUILT) else e["hash"]]
                                            for p, e in found["tree"].items())})
            commit = (found.get("parents") or [found.get("parent")])[0] or ""
        refs[_VARIES.sub("*", ref)] = history
    return name, {"state": report["state"], "counts": report["counts"], "refs": refs}


def _steady(one: Any, two: Any) -> Any:
    """`one` where both runs agree, "*" where they differ."""
    if "*" in (one, two):
        return "*"
    if isinstance(one, dict) and isinstance(two, dict) and one.keys() == two.keys():
        return {key: _steady(one[key], two[key]) for key in one}
    if isinstance(one, list) and isinstance(two, list) and len(one) == len(two):
        return [_steady(a, b) for a, b in zip(one, two)]
    return one if one == two else "*"


def _matches(found: Any, expected: Any) -> bool:
    if expected == "*":
        return True
    if isinstance(expected, dict):
        return isinstance(found, dict) and found.keys() == expected.keys() and all(
            _matches(found[key], value) for key, value in expected.items())
    if isinstance(expected, list):
        return isinstance(found, list) and len(found) == len(expected) and all(map(_matches, found, expected))
    return found == expected


def the_golden_project(self: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                       request: pytest.FixtureRequest) -> None:
    name, found = _result(self, tmp_path / "into", monkeypatch)
    kind = type(self).__name__.removeprefix("Test").removesuffix("Conformance").lower()
    kinds = [kind if kind != name else ""]
    if hasattr(request.node, "callspec"):  # a sample per form of the source, such as MLflow's two stores
        kinds.append(request.node.callspec.id)
    stored = GOLDEN / ("-".join([name, *filter(None, kinds)]) + ".json")
    update = os.environ.get("AV_UPDATE_GOLDEN")
    if update:
        if update == "merge":  # a second process: other ports, other times
            other = json.loads(stored.read_text(encoding="utf-8"))
        else:
            other = _result(self, tmp_path / "again", monkeypatch)[1]
        stored.write_text(json.dumps(_steady(found, other), indent=1, sort_keys=True) + "\n", encoding="utf-8",
                          newline="\n")
    expected = json.loads(stored.read_text(encoding="utf-8"))
    assert _matches(found, expected), json.dumps(found, indent=1, sort_keys=True)


class Golden:
    test_the_golden_project = the_golden_project
