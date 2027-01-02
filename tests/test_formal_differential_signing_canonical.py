"""`signing` canonical bytes, fingerprint and verdicts against their Lean model."""
from __future__ import annotations

from av_areas.system.service.formal import load_cases
import base64

import pytest

from av_core import signing
from av_core.signing import canonical_commit_bytes, format_fingerprint, verify_signature

crypto = pytest.importorskip("cryptography")


def _commit(case_input):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    key = Ed25519PrivateKey.generate()
    pub_hex = key.public_key().public_bytes_raw().hex()
    payload = {"message": "m", "parent": "p"}
    if not case_input["has_signature"]:
        return payload
    sig_bytes = key.sign(canonical_commit_bytes(payload) if case_input["valid"] else b"different bytes")
    payload["signature"] = {
        "algo": signing.ALGO if case_input["algo_ok"] else "rsa",
        "public_key": pub_hex if case_input["key_ok"] else "zz",
        "sig": base64.b64encode(sig_bytes).decode() if case_input["sig_ok"] else "!!not base64!!",
    }
    return payload


def test_python_matches_the_lean_model():
    kinds = set()
    for index, case in enumerate(load_cases("signing_canonical")["cases"]):
        g, want, kind = case["input"], case["expected"], case["kind"]
        kinds.add(kind)
        if kind == "verdict":
            ok, reason = verify_signature(_commit(g))
            assert reason.startswith(want["verdict"]), (index, g, reason)
            assert ok == (want["verdict"] == "verified")
        elif kind == "fingerprint":
            assert format_fingerprint(g["digest"]) == want["fingerprint"], (index, g)
        elif kind == "signed_bytes":
            assert canonical_commit_bytes(g["doc"]).decode() == want["bytes"], (index, g)
    assert kinds == {"verdict", "fingerprint", "signed_bytes"}


def test_the_signature_never_changes_the_signed_bytes():
    doc = {"message": "m", "timestamp": "2026-01-01T00:00:00Z"}
    assert canonical_commit_bytes({**doc, "signature": {"sig": "x"}}) == canonical_commit_bytes(doc)


def test_timestamp_spellings_of_one_instant_sign_identically():
    a = canonical_commit_bytes({"timestamp": "2026-01-01T00:00:00Z"})
    b = canonical_commit_bytes({"timestamp": "2026-01-01T00:00:00+00:00"})
    assert a == b
