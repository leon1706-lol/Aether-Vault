"""Recorded cache steps replayed through the proven serving rule."""
from __future__ import annotations

import hashlib

import pytest

from av_driver.cache.store import Cache
from av_driver.core import trace
from av_driver.errors import DriverError


def put(cache, tmp_path, content, name="src"):
    source = tmp_path / name
    source.write_bytes(content)
    digest = hashlib.sha256(content).hexdigest()
    cache.adopt(source, digest, "me")
    return digest


def test_a_real_run_has_no_violation(tmp_path, monkeypatch):
    record = tmp_path / "trace"
    monkeypatch.setenv(trace.VARIABLE, str(record))
    cache = Cache(tmp_path / "cache", budget_bytes=1 << 20)
    digest = put(cache, tmp_path, b"one" * 100)
    with cache.reading("me", digest) as path:
        assert path is not None
    cache.path_of(digest).write_bytes(b"damaged" * 40)
    cache.close()
    cache = Cache(tmp_path / "cache", budget_bytes=1 << 20)  # a new start checks again
    assert cache.open("me", digest) is None
    with pytest.raises(DriverError):
        cache.adopt(tmp_path / "src", "0" * 64, "me")
    put(cache, tmp_path, b"one" * 100)
    cache.evict(0)
    cache.close()
    lines = record.read_text(encoding="utf-8").splitlines()
    assert trace.check(lines) == []
    assert {"arrive", "serve", "evict"} <= {line.split('"')[3] for line in lines}


def test_an_unverified_serve_is_reported():
    d = "a" * 64
    line = lambda e, got="": f'{{"e":"{e}","d":"{d}","got":"{got}"}}'
    assert "was served while missing" in trace.check([line("serve")])[0]
    assert "was served while failed" in trace.check([line("arrive", "b" * 64), line("serve")])[0]
    assert trace.check([line("arrive", "b" * 64), line("arrive", d), line("serve"), line("arrive", d), line("serve")]) == []
    assert "served while missing" in trace.check([line("arrive", d), line("evict"), line("serve")])[0]
    assert "without ever being hashed" in trace.check([line("trust"), line("serve")])[0]
    assert trace.check([line("trust"), line("serve")], allow_trust=True) == []


def test_a_trusted_stamp_is_marked(tmp_path, monkeypatch):
    cache = Cache(tmp_path / "cache", budget_bytes=1 << 20, verify="stamp")
    digest = put(cache, tmp_path, b"two" * 100)
    cache.close()
    record = tmp_path / "trace"
    monkeypatch.setenv(trace.VARIABLE, str(record))
    cache = Cache(tmp_path / "cache", budget_bytes=1 << 20, verify="stamp")
    with cache.reading("me", digest):
        pass
    cache.close()
    lines = record.read_text(encoding="utf-8").splitlines()
    assert trace.check(lines) and trace.check(lines, allow_trust=True) == []


def record(event, d="a" * 64, got="", **more):
    import json

    return json.dumps({"e": event, "d": d, "got": got, **more})


def test_a_read_against_the_model_is_reported():
    d = "a" * 64
    ready = [record("arrive", got=d, by="c1")]
    assert trace.check([*ready, record("serve", by="c1"), record("acquire", by="c1"), record("release", by="c1"),
                        record("evict", by="c1")]) == []
    assert "started while it was missing" in trace.check([record("acquire", by="c1")])[0]
    assert "that never started" in trace.check([record("release", by="c1")])[0]
    held = [*ready, record("acquire", by="c1")]
    assert "was dropped while 1 read(s) used it" in trace.check([*held, record("evict", by="c1")])[0]
    assert trace.check([*held, record("damaged", by="c1"), record("release", by="c1")]) == []
    # another cache's piece is not this one's; a stamp checked by an earlier start may be trusted by a later one
    assert "served while missing" in trace.check([*ready, record("serve", by="c2")])[0]
    assert trace.check([*ready, record("trust", by="c2"), record("serve", by="c2")]) == []


def test_a_queue_step_against_the_model_is_reported():
    wait, start = record("wait", by="e", size=10), record("start", by="e", size=10, w=1, l=100)
    done = record("done", by="e", size=10)
    assert trace.check([wait, start, done, record("wait", by="e", size=5), record("drop", by="e", size=5)], complete=True) == []
    assert "did `start` without being there" in trace.check([start])[0]
    assert "did `done` without being there" in trace.check([wait, done])[0]
    assert "limit was reached" in trace.check([wait, wait, start, start])[0]
    assert "1 transfer(s) still waiting" in trace.check([wait], complete=True)[0]
    assert "1 running" in trace.check([wait, start], complete=True)[0]


def test_a_write_against_the_model_is_reported():
    one, two = "1" * 64, "2" * 64
    assert trace.check([record("download", one), record("verify", one), record("put", one),
                        record("move", "c" * 64, need=[one])]) == []
    assert "published without a download" in trace.check([record("verify", one)])[0]
    assert "objects are not all stored" in trace.check([record("put", one), record("move", "c" * 64, need=[one, two])])[0]


def test_a_commit_is_noted_with_what_it_needs(tmp_path, monkeypatch):
    from types import SimpleNamespace

    out = tmp_path / "trace"
    piece = SimpleNamespace(digest="1" * 64)
    snapshot = SimpleNamespace(commit="c" * 64, files={"a": SimpleNamespace(pieces=(piece,))})
    stored = SimpleNamespace(has=lambda digest: True)
    monkeypatch.delenv(trace.VARIABLE, raising=False)
    trace.committed(stored, snapshot, ["a"])  # not recording: nothing is looked at
    monkeypatch.setenv(trace.VARIABLE, str(out))
    trace.committed(stored, snapshot, ["a", "removed"])
    assert trace.check(out.read_text(encoding="utf-8").splitlines()) == [] and '"put"' in out.read_text(encoding="utf-8")
    out.unlink()
    trace.committed(SimpleNamespace(has=lambda digest: False), snapshot, ["a"])
    assert "not all stored" in trace.check(out.read_text(encoding="utf-8").splitlines())[0]


def test_an_unknown_step_changes_no_piece():
    from av_driver.rules import trace as model

    assert model.slot_step("k", model.EMPTY_SLOT, True, "nothing") == model.EMPTY_SLOT
