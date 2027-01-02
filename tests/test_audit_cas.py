"""AV-06 / AV-07: a CAS object's id is the hash of its stored bytes, signed or not, and every read re-checks it."""
import asyncio
import hashlib
import json
import os
import re
from pathlib import Path

import pytest

os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://av_user:av_pass@127.0.0.1:1/av_cas_never_connected")
os.environ.setdefault("AV_APP_DATABASE_URL", os.environ["DATABASE_URL"])
os.environ.setdefault("REDIS_URL", "redis://127.0.0.1:1/9")

from python.av_core import signing  # noqa: E402
from python.av_engine import casobj
from python.av_server.storage import CASStorage  # noqa: E402


@pytest.fixture
def root(tmp_path):
    (tmp_path / ".av" / "objects").mkdir(parents=True)
    return tmp_path


def _signed(root, doc):
    signing.generate_keypair(root)
    sig = casobj.sign_object(doc, root)
    assert sig is not None
    return {**doc, "signature": sig}


async def _stream(data):
    yield data


def _upload(tmp_path, oid, data):
    """The registry's own upload check (storage.store_object), without the database around it."""
    store = CASStorage(tmp_path / "server-data")
    return asyncio.run(store.store_object(oid, _stream(data)))


def test_cas_object_id_matches_stored_bytes(root):
    doc = {"kind": "plan", "steps": [1, 2, 3]}
    oid = casobj.write_object(root, doc)
    assert hashlib.sha256(casobj.object_path(root, oid).read_bytes()).hexdigest() == oid
    assert casobj.read_object(root, oid) == doc


def test_unsigned_cas_object_upload_succeeds(root, tmp_path):
    oid = casobj.write_object(root, {"kind": "lessons", "n": 1})
    assert _upload(tmp_path, oid, casobj.object_path(root, oid).read_bytes()).exists()


@pytest.mark.parametrize("kind", ["policy_pack", "improver_manifest"])
def test_signed_cas_object_upload_succeeds(root, tmp_path, kind):
    doc = _signed(root, {"kind": kind, "rules": ["a", "b"]})
    oid = casobj.write_object(root, doc)
    assert _upload(tmp_path, oid, casobj.object_path(root, oid).read_bytes()).exists()
    assert casobj.verify_object(casobj.read_object(root, oid)) == (True, "verified")


def test_signed_policy_pack_upload_succeeds(root, tmp_path):
    test_signed_cas_object_upload_succeeds(root, tmp_path, "policy_pack")


def test_signed_improver_manifest_upload_succeeds(root, tmp_path):
    test_signed_cas_object_upload_succeeds(root, tmp_path, "improver_manifest")


def test_tampered_cas_object_is_rejected_on_read(root):
    oid = casobj.write_object(root, {"kind": "plan", "budget": 10})
    path = casobj.object_path(root, oid)
    path.write_bytes(path.read_bytes().replace(b"10", b"99"))
    assert casobj.read_object(root, oid) is None


def test_read_object_rejects_modified_json_that_still_parses(root):
    oid = casobj.write_object(root, {"a": 1, "b": 2})
    path = casobj.object_path(root, oid)
    path.write_text(json.dumps({"a": 1, "b": 2}, indent=2))  # same document, not the stored bytes
    assert casobj.read_object(root, oid) is None


def test_read_object_rejects_wrong_object_id(root):
    one = casobj.write_object(root, {"x": 1})
    two = casobj.object_id({"x": 2})
    casobj.object_path(root, two).parent.mkdir(parents=True, exist_ok=True)
    casobj.object_path(root, two).write_bytes(casobj.object_path(root, one).read_bytes())
    assert casobj.read_object(root, two) is None


@pytest.mark.parametrize("data", [b"not json", b"[1, 2]", b"\xff\xfe", b"", b'"text"'])
def test_read_object_rejects_noncanonical_or_invalid_document(root, data):
    oid = hashlib.sha256(data).hexdigest()
    path = casobj.object_path(root, oid)
    path.parent.mkdir(parents=True)
    path.write_bytes(data)
    assert casobj.read_object(root, oid) is None


def test_absent_object_reads_as_none(root):
    assert casobj.read_object(root, "ab" * 32) is None


def test_signature_change_has_documented_object_id_behavior(root):
    doc = _signed(root, {"kind": "plan"})
    other = {**doc, "signature": {**doc["signature"], "signed_at": "2030-01-01T00:00:00+00:00"}}
    assert casobj.object_id(doc) != casobj.object_id(other)  # the signature is content
    oid = casobj.write_object(root, doc)
    casobj.object_path(root, oid).write_bytes(casobj.canonical_bytes(other, exclude=()))
    assert casobj.read_object(root, oid) is None


def test_legacy_local_signed_object_is_still_read(root):
    doc = _signed(root, {"kind": "plan"})
    legacy_id = hashlib.sha256(casobj.canonical_bytes(doc)).hexdigest()  # id over the signature-less bytes
    path = casobj.object_path(root, legacy_id)
    path.parent.mkdir(parents=True)
    path.write_bytes(json.dumps(doc, sort_keys=True).encode())
    assert casobj.read_object(root, legacy_id) == doc


def test_write_object_replaces_a_damaged_file(root):
    doc = {"kind": "plan", "v": 1}
    oid = casobj.write_object(root, doc)
    casobj.object_path(root, oid).write_bytes(b"garbage")
    assert casobj.write_object(root, doc) == oid
    assert casobj.read_object(root, oid) == doc
    assert not list(casobj.object_path(root, oid).parent.glob("*.tmp*"))


def test_all_cas_consumers_use_verified_reads():
    """No module may open a CAS object's file itself: every read goes through casobj.read_object."""
    pattern = re.compile(r"object_path\([^)]*\)\s*\.\s*(read_text|read_bytes|open)\b|open\(\s*casobj\.object_path")
    offenders = []
    for base in ("python/av_core", "python/av_engine", "python/av_cli", "python/av_sdk", "python/av_server"):
        for path in Path(base).rglob("*.py"):
            if path.name != "casobj.py" and pattern.search(path.read_text(encoding="utf-8")):
                offenders.append(str(path))
    assert offenders == []


@pytest.mark.parametrize("patch,reason", [
    ({"public_key": "zz"}, "malformed public key"),
    ({"public_key": None}, "malformed public key"),
    ({"sig": "not base64!!"}, "malformed signature bytes"),
    ({"sig": "A!AAA"}, "malformed signature bytes"),
    ({"sig": None}, "malformed signature bytes"),
])
def test_malformed_signature_fields_fail_verification(root, patch, reason):
    doc = _signed(root, {"kind": "x", "n": 1})
    ok, why = casobj.verify_object({**doc, "signature": {**doc["signature"], **patch}})
    assert ok is False and reason in why


def test_missing_signature_key_fields_fail_verification(root):
    doc = _signed(root, {"kind": "x", "n": 1})
    for key, reason in (("public_key", "malformed public key"), ("sig", "malformed signature bytes")):
        sig = {k: v for k, v in doc["signature"].items() if k != key}
        ok, why = casobj.verify_object({**doc, "signature": sig})
        assert ok is False and reason in why


def test_write_object_replaces_an_unreadable_existing_file(root, monkeypatch):
    doc = {"kind": "x", "n": 7}
    oid = casobj.write_object(root, doc)
    real = Path.read_bytes
    calls = {"n": 0}

    def flaky(self):
        calls["n"] += 1
        if calls["n"] == 1:
            raise OSError("unreadable")
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", flaky)
    assert casobj.write_object(root, doc) == oid
