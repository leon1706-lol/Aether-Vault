"""identity cache, audit-signing without crypto, device-flow races, secrets, run metrics, posix locking, signed objects."""
import asyncio
import json
import sys
import types

import pytest

from python.av_core import signing
from python.av_engine import fsutil
from python.av_engine import casobj
from python.av_areas.runs.service import runtable
from python.av_server import audit_signing, device_flow, identity, sso_crypto
from av_engine import remote


def run(coro):
    return asyncio.run(coro)


def test_identity_helpers_and_cache_eviction(monkeypatch):
    assert identity._utcnow_naive().tzinfo is None
    assert identity.Principal("owner", "t", "env_token").is_owner is True
    identity._principal_cache.clear()
    identity._principal_cache["gone"] = (0.0, None)
    assert identity._cache_get("gone") == (False, None) and "gone" not in identity._principal_cache
    identity.invalidate_cached_token("raw")
    monkeypatch.setattr(identity, "AUTH_CACHE_MAX_ENTRIES", 2)
    identity._cache_put("a", None)
    identity._cache_put("b", None)
    identity._cache_put("c", None)
    assert len(identity._principal_cache) == 2 and "c" in identity._principal_cache
    identity._principal_cache.clear()


def test_audit_signing_without_crypto_or_key(tmp_path, monkeypatch):
    monkeypatch.setattr(audit_signing, "_crypto", lambda: None)
    assert audit_signing.ensure_keypair() is None and audit_signing.sign("h") is None
    assert audit_signing.public_key_hex() is None and audit_signing.verify("h", "00", "00") is False
    monkeypatch.undo()
    monkeypatch.delenv("AV_AUDIT_SIGNING_KEY_PATH", raising=False)
    assert audit_signing.ensure_keypair() is None and audit_signing.public_key_hex() is None
    pytest.importorskip("cryptography")
    key = tmp_path / "k" / "audit.pem"
    monkeypatch.setenv("AV_AUDIT_SIGNING_KEY_PATH", str(key))
    assert audit_signing.sign("h") is None
    assert audit_signing.ensure_keypair() == (key, key.with_suffix(".pem.pub"))
    assert audit_signing.ensure_keypair()[0] == key
    pub = audit_signing.public_key_hex()
    key.with_suffix(".pem.pub").unlink()
    assert audit_signing.public_key_hex() == pub
    assert audit_signing.verify("h", audit_signing.sign("h"), pub) is True


class Redis:
    def __init__(self):
        self.data, self.ttls = {}, {}

    async def set(self, key, value, ex=None):
        self.data[key] = value
        self.ttls[key] = ex

    async def get(self, key):
        return self.data.get(key)

    async def ttl(self, key):
        return -1

    async def delete(self, key):
        self.data.pop(key, None)


def test_device_flow_handles_expired_codes(monkeypatch):
    redis = Redis()
    monkeypatch.setattr(device_flow.cache, "_client", redis)
    codes = run(device_flow.create("p", 60))
    assert run(device_flow.lookup_by_user_code("NOPE")) is None
    redis.data.pop(f"av:device:code:{codes['device_code']}")
    assert run(device_flow.lookup_by_user_code(codes["user_code"])) is None
    assert run(device_flow.approve("NOPE", "tok")) is False
    assert run(device_flow.approve(codes["user_code"], "tok")) is False
    redis.data[f"av:device:code:{codes['device_code']}"] = json.dumps({"status": "pending"})
    assert run(device_flow.approve(codes["user_code"], "tok")) is True
    assert redis.ttls[f"av:device:code:{codes['device_code']}"] == 60


def test_secret_encryption_refuses_when_it_cannot_protect_the_value(monkeypatch):
    pytest.importorskip("cryptography")  # the key-missing branch needs the real Fernet
    monkeypatch.setattr(sso_crypto, "_fernet", lambda: None)
    assert sso_crypto.encrypt_config({"issuer": "x"}) == {"issuer": "x"}
    secret = sso_crypto.SECRET_CONFIG_KEYS[0]
    with pytest.raises(sso_crypto.SecretsUnavailable, match="cryptography"):
        sso_crypto.encrypt_config({secret: "s"})
    monkeypatch.undo()
    monkeypatch.delenv("AV_SECRET_KEY", raising=False)
    with pytest.raises(sso_crypto.SecretsUnavailable, match="AV_SECRET_KEY"):
        sso_crypto.encrypt_config({secret: "s"})


def test_run_metrics_skip_bad_sweeps_and_a_failing_registry(tmp_path, monkeypatch):
    from python.av_areas.runs.service import sweeps

    sweeps_dir = tmp_path / "sw"
    sweeps_dir.mkdir()
    (sweeps_dir / "bad.json").write_text("{nope")
    monkeypatch.setattr(sweeps, "sweeps_dir", lambda root: sweeps_dir)
    monkeypatch.setattr(runtable, "commit_metrics_for_run", lambda root, run_id: None)
    client = types.SimpleNamespace(server_url="http://r", server_available=lambda: True,
                                   session=types.SimpleNamespace(get=lambda url: types.SimpleNamespace(json=lambda: {"metrics_summary": {"loss": 1}})))
    monkeypatch.setattr(remote, "registry", lambda root: client)
    assert runtable.run_metrics(tmp_path, "r1") == ({"loss": 1}, "registry")
    monkeypatch.setattr(remote, "registry", lambda root: (_ for _ in ()).throw(RuntimeError("down")))
    assert runtable.run_metrics(tmp_path, "r1")[0] == {}


def test_version_falls_back_to_package_metadata_then_dev(monkeypatch):
    import av_core

    monkeypatch.delattr(av_core, "_version", raising=False)
    monkeypatch.setitem(sys.modules, "av_core._version", None)
    import importlib.metadata as metadata

    monkeypatch.setattr(metadata, "version", lambda name: "9.9.9")
    assert fsutil.get_version() == "9.9.9"
    monkeypatch.setattr(metadata, "version", lambda name: (_ for _ in ()).throw(RuntimeError("none")))
    assert fsutil.get_version() == "dev"


class FakeOs:
    name = "posix"

    def __getattr__(self, attr):
        import os

        return getattr(os, attr)


def test_posix_locking_uses_flock_and_tolerates_errors(tmp_path, monkeypatch):
    calls = []
    fake = types.SimpleNamespace(LOCK_EX=1, LOCK_NB=2, LOCK_UN=8,
                                 flock=lambda fd, op: calls.append(op))
    monkeypatch.setitem(sys.modules, "fcntl", fake)
    monkeypatch.setattr(fsutil, "os", FakeOs())
    with open(tmp_path / "lock", "w+") as handle:
        assert fsutil._try_os_lock(handle) is True
        fsutil._os_unlock(handle)
        assert calls == [3, 8]
        fake.flock = lambda fd, op: (_ for _ in ()).throw(OSError("busy"))
        assert fsutil._try_os_lock(handle) is False
        fsutil._os_unlock(handle)


def test_read_with_retry_gives_up_after_the_last_attempt(tmp_path, monkeypatch):
    target = tmp_path / "f"
    target.write_text("x")
    original = type(target).read_text

    def locked(self, *a, **k):
        raise PermissionError("locked")

    monkeypatch.setattr(type(target), "read_text", locked)
    with pytest.raises(PermissionError):
        fsutil.read_text_with_retry(target, attempts=2, wait_seconds=0)
    monkeypatch.setattr(type(target), "read_text", original)


def test_object_signing_edge_cases(tmp_path, monkeypatch):
    pytest.importorskip("cryptography")  # the malformed-key branches run only with the real backend
    monkeypatch.setattr(signing, "private_key_path", lambda root: tmp_path / "key")
    (tmp_path / "key").write_bytes(b"x")

    def unavailable():
        raise signing.SigningUnavailable("no crypto")

    monkeypatch.setattr(signing, "_crypto", unavailable)
    assert casobj.sign_object({"a": 1}, tmp_path) is None
    assert casobj.verify_object({"signature": {"algo": signing.ALGO}}) == (False, "no crypto")
    monkeypatch.undo()
    assert casobj.verify_object({"signature": {"algo": signing.ALGO, "public_key": "zz", "sig": "x"}})[1].startswith("malformed public key")
    pub = "00" * 32
    ok, reason = casobj.verify_object({"signature": {"algo": signing.ALGO, "public_key": pub, "sig": "***"}})
    assert ok is False and reason.startswith("malformed signature bytes")


def test_timestamps_that_are_not_dates_are_signed_verbatim():
    assert signing._canonical_timestamp("not-a-time") == "not-a-time"
    assert signing._canonical_timestamp(None) is None
