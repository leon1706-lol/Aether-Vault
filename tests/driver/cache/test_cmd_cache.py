"""`av driver cache ...` through the real click group, against a real repository."""
from __future__ import annotations

import json
import os
import struct

import pytest
from click.testing import CliRunner

from av_cli.main import cli
from av_driver import api
from av_sdk import storage
from tests.driver.core.test_cmd_driver import data, run


def av(*args):
    result = CliRunner().invoke(cli, list(args))
    assert result.exit_code == 0, result.output
    return result


def safetensors(tensors):
    header, offset, blobs = {}, 0, []
    for name, blob in tensors.items():
        header[name] = {"dtype": "U8", "shape": [len(blob)], "data_offsets": [offset, offset + len(blob)]}
        offset += len(blob)
        blobs.append(blob)
    head = json.dumps(header).encode()
    return struct.pack("<Q", len(head)) + head + b"".join(blobs)


@pytest.fixture
def vault(repo):
    pytest.importorskip("aether_core")
    av("config", "1")
    (repo / "train.py").write_text("print('hi')\n")
    (repo / "data").mkdir()
    (repo / "data" / "a.bin").write_bytes(os.urandom(2000))
    (repo / "model.safetensors").write_bytes(safetensors({"a": b"A" * 1_300_000, "b": b"B" * 1_100_000}))
    av("add", ".")
    av("commit", "-m", "first", "--no-upload")
    return repo


def test_status_stats_verify_and_clear_on_an_empty_cache():
    assert "0 objects" in run("cache", "status").output
    assert data(run("cache", "stats", json_mode=True))["objects"] == 0
    assert "objects: 0" in run("cache", "stats").output
    assert "Checked 0" in run("cache", "verify").output
    assert "Dropped 0" in run("cache", "clear", "--yes").output
    assert run("cache", "clear", input="n\n").exit_code != 0
    assert data(run("cache", "clear", "--yes", json_mode=True))["dropped"] == 0


def test_warming_a_real_repository_fills_the_cache_and_a_second_warm_downloads_nothing(vault):
    out = run("cache", "warm", "--repo", str(vault), "--ref", "HEAD", json_mode=True)
    report = data(out)
    assert out.exit_code == 0 and report["ok"] and report["fetched"] == report["pieces"] > 0 and report["already_cached"] == 0
    again = data(run("cache", "warm", "--repo", str(vault), json_mode=True))
    assert again["fetched"] == 0 and again["already_cached"] == report["pieces"]
    stats = data(run("cache", "stats", json_mode=True))
    assert stats["objects"] == report["pieces"] and stats["grants"] == report["pieces"]
    assert "pieces" in run("cache", "warm", "--repo", str(vault)).output
    assert data(run("cache", "verify", json_mode=True))["damaged"] == []


def test_warming_only_chosen_paths_and_layers(vault):
    snap = storage.open_repository(vault).resolve("HEAD")
    one = data(run("cache", "warm", "--repo", str(vault), "--path", "data", json_mode=True))
    assert one["pieces"] == len(snap.files["data/a.bin"].pieces)
    layered = data(run("cache", "warm", "--repo", str(vault), "--path", "model.safetensors", "--layer", "a", json_mode=True))
    names = {p.name for p in snap.files["model.safetensors"].pieces if p.name in ("a", "__header__")}
    assert layered["pieces"] == len(names) and layered["ok"]


def test_a_second_scope_must_prove_its_right_and_pins_survive_clear(vault, tmp_path):
    run("cache", "warm", "--repo", str(vault), json_mode=True)
    snap = storage.open_repository(vault).resolve("HEAD")
    digest = snap.files["train.py"].pieces[0].digest
    assert data(run("cache", "pin", "keep", digest, json_mode=True))["unpinned"] is False
    total = data(run("cache", "stats", json_mode=True))["objects"]
    assert data(run("cache", "clear", "--yes", json_mode=True))["dropped"] == total - 1
    assert data(run("cache", "stats", json_mode=True))["objects"] == 1
    run("cache", "pin", "two", digest)
    assert data(run("cache", "unpin", "two", digest, json_mode=True))["digests"] == [digest]
    assert data(run("cache", "unpin", "keep", json_mode=True))["unpinned"] is True
    assert data(run("cache", "clear", "--yes", json_mode=True))["dropped"] == 1
    assert run("cache", "pin", "keep", "not-a-digest", json_mode=True).exit_code == 15


def test_damage_is_reported_with_the_integrity_exit_code(vault):
    run("cache", "warm", "--repo", str(vault), "--path", "train.py", json_mode=True)
    cache = api.open_cache()
    try:
        digest = next(iter(cache._db.execute("select digest from objects")))[0]
        cache.path_of(digest).write_bytes(b"x")
    finally:
        cache.close()
    out = run("cache", "verify", json_mode=True)
    assert out.exit_code == 26 and json.loads(out.output)["error"]["code"] == "integrity_failed"
    assert run("cache", "warm", "--repo", str(vault), "--path", "train.py").exit_code == 0  # fetched again
    assert run("cache", "verify").exit_code == 0


def test_a_bad_repository_and_a_bad_remote_are_validation_errors(tmp_path):
    out = run("cache", "warm", "--repo", str(tmp_path), json_mode=True)
    assert out.exit_code != 0 and json.loads(out.output)["ok"] is False
    out = run("cache", "warm", "--repo", "remote://", json_mode=True)
    assert out.exit_code == 15 and "names no project" in json.loads(out.output)["error"]["message"]


def test_a_failed_piece_fails_the_command(vault, monkeypatch):
    def broken(repository, scope, ref, paths=None, layers=None, archives=False):
        return {"commit": "a" * 64, "files": 1, "pieces": 2, "already_cached": 0, "fetched": 1, "failed": ["boom"], "bytes": 5, "ok": False}

    monkeypatch.setattr(api, "cache_warm", broken)
    out = run("cache", "warm", "--repo", str(vault), json_mode=True)
    assert out.exit_code == 15 and "boom" in json.loads(out.output)["error"]["message"]


def test_without_the_package_the_cache_commands_exit_28(monkeypatch):
    from av_cli import cmd_driver

    monkeypatch.setattr(cmd_driver, "driver_installed", lambda: False)
    assert run("cache", "status", json_mode=True).exit_code == 28


def test_sizes_are_shown_in_plain_units():
    from av_cli.cmd_driver import _size_text

    assert _size_text(512) == "512 B" and _size_text(2048) == "2.0 KB" and _size_text(5 * 1024**3) == "5.0 GB" and "TB" in _size_text(5 * 1024**4)


@pytest.fixture
def registry(vault, monkeypatch):
    from tests.driver.stubregistry import StubRegistry

    stub = StubRegistry(vault)
    seen = []

    def fake_resolve(root, cfg=None, remote=None):
        seen.append(remote)
        return stub.url, "tok"

    import av_cli.core as core

    monkeypatch.setattr(core, "resolve_remote", fake_resolve)
    monkeypatch.setattr(core, "find_repo_root", lambda *a, **k: vault)
    stub.seen = seen
    yield stub
    stub.stop()


def test_warming_from_a_registry_verifies_every_byte(registry, vault):
    out = run("cache", "warm", "--repo", "remote://demo", "--path", "data", json_mode=True)
    assert out.exit_code == 0 and data(out)["ok"] and registry.count("GET", "/api/objects/") >= 1 and registry.seen == [None]
    run("cache", "clear", "--yes")
    run("cache", "warm", "--repo", "remote://origin2/demo", "--path", "train.py")
    assert registry.seen[-1] == "origin2"


def test_a_registry_that_sends_wrong_bytes_fails_the_warm_and_caches_nothing_wrong(registry, vault):
    snap = storage.open_repository(vault).resolve("HEAD")
    digest = snap.files["train.py"].pieces[0].digest
    registry.flip_byte_in.add(digest)
    out = run("cache", "warm", "--repo", "remote://demo", "--path", "train.py", json_mode=True)
    assert out.exit_code == 15 and "could not be fetched" in json.loads(out.output)["error"]["message"]
    assert data(run("cache", "stats", json_mode=True))["objects"] == 0


def test_a_repository_without_a_remote_says_how_to_add_one(vault, monkeypatch):
    import av_cli.core as core

    monkeypatch.setattr(core, "resolve_remote", lambda *a, **k: ("", None))
    monkeypatch.setattr(core, "find_repo_root", lambda *a, **k: vault)
    out = run("cache", "warm", "--repo", "remote://demo", json_mode=True)
    assert out.exit_code == 15 and "av remote add" in json.loads(out.output)["error"]["message"]


def test_the_scope_separates_folders_and_accounts(vault, monkeypatch, registry):
    from av_cli.driver_repo import open_spec

    repo, scope = open_spec(str(vault))
    assert scope == f"local:{repo.root}"
    r1, s1 = open_spec("remote://demo")
    r1.close()
    import av_cli.core as core

    monkeypatch.setattr(core, "resolve_remote", lambda *a, **k: (registry.url, "other-token"))
    r2, s2 = open_spec("remote://demo")
    r2.close()
    assert s1.startswith("remote:") and s1 != s2


def test_quota_priority_and_timed_pin(vault):
    run("cache", "warm", "--repo", str(vault), "--path", "train.py", json_mode=True)
    digest = storage.open_repository(vault).resolve("HEAD").files["train.py"].pieces[0].digest
    scope = f"local:{vault}"
    shown = data(run("cache", "quota", scope, json_mode=True))
    assert shown["quota_bytes"] is None and shown["used_bytes"] > 0
    assert data(run("cache", "quota", scope, "20G", json_mode=True))["quota_bytes"] == 20 << 30
    assert "20.0 GB" in run("cache", "quota", scope).output
    assert data(run("cache", "quota", scope, "none", json_mode=True))["quota_bytes"] is None
    assert data(run("cache", "quota", scope, "1500", json_mode=True))["quota_bytes"] == 1500
    assert run("cache", "quota", scope, "lots").exit_code == 2
    assert run("cache", "quota", scope, "-5", json_mode=True).exit_code != 0
    assert data(run("cache", "priority", "5", digest, json_mode=True))["priority"] == 5
    assert run("cache", "priority", "5", "not-a-digest", json_mode=True).exit_code != 0
    assert "for 2h" in run("cache", "pin", "job", digest, "--for", "2h").output
    assert run("cache", "pin", "job", digest, "--for", "soon").exit_code == 2
    for text, seconds in (("90s", 90), ("2m", 120), ("1d", 86400), ("45", 45)):
        from av_cli.cmd_driver import _seconds

        assert _seconds(text) == seconds
    from av_cli.cmd_driver import _bytes

    assert _bytes("2k") == 2048 and _bytes("1T") == 1 << 40 and _bytes("7") == 7


def test_a_negative_quota_is_refused_by_the_api(vault):
    with pytest.raises(api.DriverError):
        api.cache_quota("x", -1)


def test_clear_and_stats_cover_hot_copies(vault):
    cache = api.open_cache()
    hot = cache.root / "hot"
    hot.mkdir(exist_ok=True)
    (hot / ("a" * 64)).write_bytes(b"x" * 10)
    (hot / ("b" * 64 + ".1.part")).write_bytes(b"y")
    cache.close()
    assert api.cache_stats()["hot_bytes"] == 10
    assert api.cache_clear()["freed_bytes"] == 10
    assert api.cache_stats()["hot_bytes"] == 0


def test_a_priority_for_a_project_or_a_path_holds_for_what_is_fetched_later(vault):
    from av_driver import api

    files = storage.open_repository(vault).resolve("HEAD").files
    model = {p.digest for p in files["model.safetensors"].pieces}
    every = {p.digest for entry in files.values() for p in entry.pieces}
    set_first = data(run("cache", "priority", "3", "--repo", str(vault), "--path", "model.safetensors", json_mode=True))
    assert set(set_first["digests"]) == model

    def priorities():
        cache = api.open_cache()
        try:
            return {d: p for d, p in cache._db.execute("select digest,priority from objects").fetchall()}
        finally:
            cache.close()

    run("cache", "warm", "--repo", str(vault), json_mode=True)
    assert {d for d, p in priorities().items() if p == 3} == model
    assert set(data(run("cache", "priority", "0", "--repo", str(vault), "--ref", "HEAD", json_mode=True))["digests"]) == every
    assert not any(priorities().values())
    run("cache", "clear", "--yes")
    run("cache", "warm", "--repo", str(vault), json_mode=True)
    assert not any(priorities().values())  # 0 forgot the earlier choice
    assert run("cache", "priority", "1", json_mode=True).exit_code != 0
    assert run("cache", "priority", "1", "--path", "data", json_mode=True).exit_code != 0
