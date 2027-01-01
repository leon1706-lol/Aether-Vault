"""A commit received from a registry must hash to its own id before anything from it is stored."""
from __future__ import annotations

import base64
import hashlib
import zlib

import pytest

from python.av_engine import sync
from python.av_engine.exceptions import IntegrityFailedError
from python.av_core.signing import canonical_commit_bytes


from .conftest import needs_main

def row(**payload):
    data = canonical_commit_bytes({"message": "m", "parents": ["p"], "tree": {"a": {"hash": "h"}},
                                   "author": "me", **payload})
    return {"hash": hashlib.sha256(data).hexdigest(), "payload": base64.b64encode(zlib.compress(data)).decode(),
            "message": "rewritten by the server", "author": "other", "tree": {}}


def test_the_exact_commit_is_rebuilt_from_the_payload():
    received = row(run_id="r1")
    commit = sync.normalize_commit_row({**received, "signature": {"sig": "x"}})
    assert commit["message"] == "m" and commit["run_id"] == "r1" and commit["hash"] == received["hash"]
    assert commit["signature"] == {"sig": "x"} and commit["tags"] == [] and commit["metrics"] == {}


@pytest.mark.parametrize("broken", [
    {"payload": base64.b64encode(zlib.compress(b'{"message": "tampered"}')).decode()},
    {"payload": "not base64!"},
    {"payload": base64.b64encode(b"not zlib").decode()},
    {"payload": base64.b64encode(zlib.compress(b"x" * 100)[:-4]).decode()},
])
def test_a_payload_that_does_not_match_is_refused(broken):
    with pytest.raises(IntegrityFailedError, match="does not match its hash"):
        sync.normalize_commit_row({**row(), **broken})


def test_a_payload_that_is_not_a_commit_object_is_refused():
    data = b"[1]"
    with pytest.raises(IntegrityFailedError):
        sync.verified_payload({"hash": hashlib.sha256(data).hexdigest(),
                               "payload": base64.b64encode(zlib.compress(data)).decode()})


def test_an_older_registry_sends_none():
    commit = sync.normalize_commit_row({"hash": "h", "parent_hash": "p", "tree": {}})
    assert commit["parents"] == ["p"] and commit["author"] == "anonymous"


@needs_main
def test_server_payload_helpers():
    from python.av_server.server import _commit_payload, _payload_out

    commit = {"message": "m", "tree": {}, "timestamp": "2026-01-01T00:00:00Z"}
    digest = hashlib.sha256(canonical_commit_bytes(commit)).hexdigest()
    stored = _commit_payload({**commit, "hash": digest, "signature": {}}, digest)
    assert sync.verified_payload({"hash": digest, "payload": _payload_out(stored)})["message"] == "m"
    assert _commit_payload(commit, "0" * 64) is None and _payload_out(None) is None
