"""Trackio, Sacred and Guild AI folders built as the tools write them; real ones when AV_TEST_TRACKIO or AV_TEST_SACRED
name folders written by the tools themselves. Guild AI needs releases with known holes, so its real run is recorded
(golden/guild, made once with guildai 0.9.0)."""
import hashlib
import json
import os
import sqlite3
import struct
from contextlib import closing
from pathlib import Path

import pytest

from av_integrations import adapters
from av_integrations.adapters import localtrackers, tfevents
from av_integrations.adapters.localtrackers import GuildSource, SacredSource, TrackioSource
from av_plugin_sdk.errors import Damaged, NotFound
from av_plugin_sdk.testing import SourceConformance
from av_plugin_sdk.types import FileItem, Scope
from golden_case import Golden

DIGEST = hashlib.sha256(b"weights").hexdigest()
RECORDED_GUILD = Path(__file__).parent / "golden" / "guild"


def trackio(root, links=True, digest=DIGEST):
    root.mkdir(exist_ok=True)
    with closing(sqlite3.connect(root / "demo.db")) as db, db:
        db.execute("CREATE TABLE metrics (id INTEGER PRIMARY KEY, run_id TEXT, timestamp TEXT, run_name TEXT, step INTEGER, metrics BLOB)")
        db.execute("CREATE TABLE configs (id INTEGER PRIMARY KEY, run_id TEXT, run_name TEXT, config BLOB, created_at TEXT)")
        if links:
            db.execute("CREATE TABLE artifacts (id INTEGER PRIMARY KEY, name TEXT)")
            db.execute("CREATE TABLE artifact_versions (id INTEGER PRIMARY KEY, artifact_id INTEGER, version INTEGER, manifest TEXT)")
            db.execute("CREATE TABLE run_artifact_links (id INTEGER PRIMARY KEY, run_id TEXT, artifact_version_id INTEGER)")
            db.execute("INSERT INTO artifacts VALUES (1, 'model')")
            db.execute("INSERT INTO artifact_versions VALUES (1, 1, 0, ?)", (json.dumps([{"path": "w.bin", "digest": digest, "size": 7}]),))
            db.execute("INSERT INTO run_artifact_links VALUES (1, 'r1', 1)")
        db.execute("INSERT INTO configs VALUES (1, 'r1', 'first', ?, '2026-01-01T00:00:00')",
                   (json.dumps({"lr": 0.1, "_Group": "g", "_Username": None}).encode(),))
        rows = [{"loss": 1.0, "nan": "NaN", "note": "hi", "img": {"_type": "trackio.image", "file_path": "demo\\first\\0\\a.png"}},
                {"loss": 0.5, "lost": {"_type": "trackio.image", "file_path": "demo/none.png"}}, [1]]
        for step, row in enumerate(rows):
            db.execute("INSERT INTO metrics VALUES (?, 'r1', ?, 'first', ?, ?)",
                       (step + 1, f"2026-01-01T00:00:0{step}", step, json.dumps(row).encode()))
        db.execute("INSERT INTO metrics VALUES (9, 'r2', '2026-02-01T00:00:00', 'second', 0, ?)", (b'{"loss": 2}',))
    for relative, data in (("media/demo/first/0/a.png", b"png"), ("media/demo/files/train.py", b"code"),
                           (f"artifacts/demo/blobs/sha256/{DIGEST[:2]}/{DIGEST}", b"weights"), ("other.db", b"not a database")):
        (root / relative).parent.mkdir(parents=True, exist_ok=True)
        (root / relative).write_bytes(data)
    return root


def sacred(root):
    for number, status in (("1", "COMPLETED"), ("2", "FAILED"), ("10", "RUNNING")):
        folder = root / number
        folder.mkdir(parents=True)
        (folder / "config.json").write_text(json.dumps({"lr": 0.1, "seed": int(number)}), encoding="utf-8")
        (folder / "out.txt").write_text("out", encoding="utf-8")
        (folder / "run.json").write_text(json.dumps({
            "status": status, "start_time": f"2026-01-01T00:00:{int(number):02d}", "stop_time": "2026-01-01T01:00:00",
            "result": 0.5, "meta": {"comment": "c"}, "host": {"hostname": "h"},
            "experiment": {"name": "toy", "sources": [["ex.py", "_sources/ex_1.py"]] + ([["gone.py", "_sources/gone"]] if number == "2" else []),
                           "repositories": [{"commit": "a" * 40}] if number == "1" else []}}), encoding="utf-8")
    (root / "1" / "metrics.json").write_text(json.dumps({"train.loss": {
        "steps": [0, 1], "values": [1.0, "bad"], "timestamps": ["2026-01-01T00:00:00"]}}), encoding="utf-8")
    (root / "_sources").mkdir()
    (root / "_sources" / "ex_1.py").write_text("print(1)", encoding="utf-8")
    return root


def message(number, wire, payload):
    key = bytes([number << 3 | wire])
    return key + (bytes([len(payload)]) + payload if wire == 2 else payload)


def event_record(step, value):
    summary = message(1, 2, message(1, 2, b"loss") + message(2, 5, struct.pack("<f", value)))
    data = message(1, 1, struct.pack("<d", 1.7e9 + step)) + message(2, 0, bytes([step])) + message(5, 2, summary)
    header = struct.pack("<Q", len(data))
    return header + struct.pack("<I", tfevents.masked(header)) + data + struct.pack("<I", tfevents.masked(data))


def guild(root):
    for name, started, status in (("a" * 32, 1_700_000_000_000_000, "0"), ("b" * 32, 1_700_000_100_000_000, "1"),
                                  ("c" * 32, 1_700_000_200_000_000, None)):
        attrs = root / "runs" / name / ".guild" / "attrs"
        attrs.mkdir(parents=True)
        (attrs.parent / "opref").write_bytes("script:/w '' '' train.py\n".encode())
        (attrs / "started").write_bytes(f"{started}\n".encode())
        (attrs / "flags").write_bytes("lr: 0.2\n".encode())
        (attrs / "label").write_bytes("lr=0.2\n".encode())
        (attrs / "env").write_bytes("SECRET_TOKEN: abc\n".encode())
        if status is not None:
            (attrs / "exit_status").write_bytes(status.encode())
            (attrs / "stopped").write_bytes(f"{started + 5_000_000}\n".encode())
        (root / "runs" / name / "model.bin").write_bytes(b"w")
        (root / "runs" / name / "home").mkdir()
        (root / "runs" / name / "home" / "cache").write_bytes(b"x")
    events = root / "runs" / ("a" * 32) / ".guild" / "events.out.tfevents.1.host"
    events.write_bytes(event_record(0, 1.0) + event_record(1, 0.5))
    (root / "runs" / ("b" * 32) / ".guild" / "events.out.tfevents.2.host").write_bytes(events.read_bytes()[:-3])
    return root


BUILD = {"trackio": (TrackioSource, trackio), "sacred": (SacredSource, sacred), "guild": (GuildSource, guild)}


class _Conformance(Golden, SourceConformance):
    kind = ""

    @pytest.fixture(autouse=True)
    def _sample(self, tmp_path):
        self.where = str(BUILD[self.kind][1](tmp_path / "data"))

    def make_source(self, ctx):
        return BUILD[self.kind][0](ctx)

    def location(self):
        return self.where


class TestTrackio(_Conformance):
    kind = "trackio"


class TestSacred(_Conformance):
    kind = "sacred"


class TestGuild(_Conformance):
    kind = "guild"


def opened(kind, root, scope=Scope()):
    source = BUILD[kind][0]()
    return source, source.inspect(str(root), scope)


def test_trackio_runs(tmp_path):
    source, seen = opened("trackio", trackio(tmp_path / "t"))
    assert seen.runs == 2 and seen.details["experiments"] == ["demo"]
    first, second = source.runs(Scope())
    assert (first.id, first.name, second.id) == ("r1", "first", "r2") and second.params == {}
    assert first.params == {"lr": 0.1} and first.tags == {"group": "g"} and first.extra["texts"] == {"note": 1}
    assert {s.name: [p.value for p in s.points] for s in first.metrics} == {"loss": [1.0, 0.5]}
    assert first.extra["not_finite"] == {"nan": 1}
    files = {i.path: i for i in first.artifacts}
    assert set(files) == {"media/demo/first/0/a.png", "artifacts/model-v0/w.bin", "project-files/train.py"}
    assert files["artifacts/model-v0/w.bin"].hashes == {"sha256": DIGEST}
    assert source.open(files["artifacts/model-v0/w.bin"]).read() == b"weights" and second.artifacts == ()


def test_trackio_older_and_broken(tmp_path):
    assert opened("trackio", trackio(tmp_path / "old", links=False))[1].runs == 2
    missing = trackio(tmp_path / "gone")
    (missing / "artifacts" / "demo" / "blobs" / "sha256" / DIGEST[:2] / DIGEST).unlink()
    assert [w.code for w in opened("trackio", missing)[1].warnings] == ["artifacts-missing"]
    with pytest.raises(Damaged, match="not SHA-256"):
        opened("trackio", trackio(tmp_path / "bad", digest="../x"))
    broken = trackio(tmp_path / "broken")
    (broken / "demo.db").write_bytes(b"SQLite format 3\0" + b"\x01" * 200)
    with pytest.raises(Damaged, match="cannot be read"):
        opened("trackio", broken)


def test_sacred_runs(tmp_path):
    source, seen = opened("sacred", sacred(tmp_path / "s"))
    runs = list(source.runs(Scope()))
    assert [r.id for r in runs] == ["1", "2", "10"] and [r.status for r in runs] == ["completed", "failed", "running"]
    assert runs[0].experiment == "toy" and runs[0].params == {"lr": 0.1, "seed": 1} and runs[0].commit == "a" * 40
    assert runs[0].metrics[0].points[0].time and runs[0].extra["not_finite"] == {"train.loss": 1}
    assert runs[0].extra["result"] == 0.5 and runs[1].commit == ""
    assert {i.path for i in runs[0].artifacts} == {"config.json", "metrics.json", "out.txt", "run.json", "sources/ex.py"}
    assert [w.code for w in seen.warnings] == ["source-missing"]


def test_guild_runs_never_copy_the_environment(tmp_path):
    source, seen = opened("guild", guild(tmp_path / "g"))
    first, second, third = source.runs(Scope())
    assert [r.status for r in (first, second, third)] == ["finished", "failed", "unfinished"]
    assert first.params == {"lr": 0.2} and first.name == "lr=0.2" and first.experiment == "train.py"
    assert first.started < first.ended and third.ended == ""
    assert [p.value for p in first.metrics[0].points] == [1.0, 0.5]
    paths = {i.path for i in first.artifacts}
    assert "model.bin" in paths and ".guild/attrs/flags" in paths
    assert ".guild/attrs/env" not in paths and not any(p.startswith("home/") for p in paths)
    assert [w.code for w in seen.warnings] == ["unfinished"]
    assert opened("guild", tmp_path / "g" / "runs")[1].runs == 3


@pytest.mark.parametrize("kind", ["trackio", "sacred", "guild"])
def test_not_that_tool(kind, tmp_path):
    assert adapters.create(kind).detect(str(tmp_path)) is None
    with pytest.raises(NotFound, match="holds no"):
        opened(kind, tmp_path)


def test_limits_and_outside_files(tmp_path, monkeypatch):
    source, _ = opened("sacred", sacred(tmp_path / "s"))
    with pytest.raises(NotFound):
        source.open(FileItem("x", 1, key="file:../../x"))
    assert source._below(tmp_path / "s" / "1" / "out.txt", "../x") is None
    big = tmp_path / "big"
    big.write_bytes(b"12345")
    with pytest.raises(Damaged, match="too large"):
        localtrackers._read(big, 4)


@pytest.mark.parametrize("kind", ["trackio", "sacred", "guild"])
def test_against_what_the_tool_wrote(kind):
    where = str(RECORDED_GUILD) if kind == "guild" else os.environ.get(f"AV_TEST_{kind.upper()}")
    if not where:
        pytest.skip(f"AV_TEST_{kind.upper()} is not set")
    source, seen = opened(kind, where)
    runs = list(source.runs(Scope()))
    assert runs and seen.runs == len(runs) and any(r.metrics for r in runs)
    for run in runs:
        for item in run.artifacts:
            data = source.open(item).read()
            assert len(data) == item.size and not item.path.endswith("attrs/env") and b"fake-value-that-must" not in data
            if "sha256" in item.hashes:
                assert hashlib.sha256(data).hexdigest() == item.hashes["sha256"]
    if kind == "sacred":
        assert runs[0].params["lr"] == 0.1 and runs[0].status == "completed"
        assert [p.step for p in runs[0].metrics[0].points] == [0, 1, 2]
    if kind == "guild":
        assert runs[0].params == {"lr": 0.2} and runs[0].status == "finished"
        assert any(s.name == "loss" for s in runs[0].metrics)


def test_other_databases_and_files_that_lead_outside(tmp_path, monkeypatch):
    root = sacred(tmp_path / "s")
    real = localtrackers.inside
    monkeypatch.setattr(localtrackers, "inside", lambda base, name: None if name.endswith("out.txt") else real(base, name))
    assert "out.txt" not in {i.path for i in next(opened("sacred", root)[0].runs(Scope())).artifacts}
    data = trackio(tmp_path / "t")
    with closing(sqlite3.connect(data / "unrelated.db")) as db, db:
        db.execute("CREATE TABLE x (y)")
    assert opened("trackio", data)[1].runs == 2
