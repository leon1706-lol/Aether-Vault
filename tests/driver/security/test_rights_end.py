"""Rights to cached registry data end on a sign-out, a lock and a refused credential."""
from __future__ import annotations

import hashlib

import pytest
from click.testing import CliRunner

from av_cli.main import cli
from av_driver import api
from av_driver.cache.service import ObjectService
from av_driver.cache.store import Cache
from av_driver.errors import DriverError
from av_driver.io.engine import Engine
from av_sdk.storage import StorageError
from tests.driver.io.faultsource import FaultySource
from av_cli import driver_frame

DATA = b"weights of a private project"
DIGEST = hashlib.sha256(DATA).hexdigest()


def held(root, *scopes):
    cache = Cache(root, budget_bytes=1 << 20)
    source = root.parent / "in"
    source.write_bytes(DATA)
    for scope in scopes:
        cache.adopt(source, DIGEST, scope)
    cache.close()


def may(root, scope):
    cache = Cache(root, budget_bytes=1 << 20)
    try:
        return cache.may_read(scope, DIGEST)
    finally:
        cache.close()


@pytest.mark.parametrize("command", [["logout"], ["account", "lock"], ["account", "remove", "me"]])
def test_signing_out_locking_and_removing_end_registry_rights(tmp_path, monkeypatch, command):
    from av_engine import accounts_store

    monkeypatch.setenv("AV_DRIVER_HOME", str(tmp_path / "driver"))
    monkeypatch.setenv("AV_HOME", str(tmp_path / "home"))
    for name in ("sign_out", "exists"):
        monkeypatch.setattr(accounts_store, name, lambda *a: False)
    monkeypatch.setattr(accounts_store, "lock", lambda name=None: "me")
    monkeypatch.setattr(accounts_store, "remove", lambda name: None)
    monkeypatch.setattr(accounts_store, "load", dict)
    monkeypatch.setattr(accounts_store, "get", lambda data, name: (name, {"kind": "local"}))
    held(tmp_path / "driver" / "cache", "remote:abc", "local:/repo")
    result = CliRunner().invoke(cli, command)
    assert result.exit_code == 0, result.output
    assert not may(tmp_path / "driver" / "cache", "remote:abc") and may(tmp_path / "driver" / "cache", "local:/repo")


def test_nothing_is_created_where_there_is_no_cache(tmp_path, monkeypatch):
    monkeypatch.setenv("AV_DRIVER_HOME", str(tmp_path / "none"))
    driver_frame.forget_cached_rights()
    assert not (tmp_path / "none").exists()


def test_a_broken_cache_does_not_keep_anybody_signed_in(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("AV_DRIVER_HOME", str(tmp_path / "driver"))
    held(tmp_path / "driver" / "cache", "remote:abc")

    def broken():
        raise OSError("disk gone")

    monkeypatch.setattr(api, "forget_rights", broken)
    driver_frame.forget_cached_rights()
    assert "disk gone" in capsys.readouterr().err


class Refusing(FaultySource):
    code = "auth_failed"

    def read(self, *args, **kwargs):
        raise StorageError(self.code, "the registry refused the credential")
        yield b""  # a generator, like the real one


@pytest.mark.parametrize("warm", [False, True])
def test_a_refused_credential_takes_away_what_it_was_granted(tmp_path, warm):
    held(tmp_path / "cache", "remote:abc")
    cache = Cache(tmp_path / "cache", budget_bytes=1 << 20)
    engine = Engine(Refusing(), cache.partial_dir(), sleep=lambda s: None)
    service = ObjectService(cache, engine, "remote:abc")
    other = "b" * 64
    try:
        if warm:
            with pytest.raises((StorageError, DriverError)):
                service.warm({other: 5})[0].result(20)
        else:
            with pytest.raises((StorageError, DriverError)):
                service.get(other, 5, timeout=20)
        assert not cache.may_read("remote:abc", DIGEST)
    finally:
        engine.close()
        cache.close()
