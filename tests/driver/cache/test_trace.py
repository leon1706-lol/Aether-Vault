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
