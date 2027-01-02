"""`daemon_protocol` framing and `daemon_common` helpers against their Lean model."""
from __future__ import annotations

from av_areas.system.service.formal import load_cases
import io
import json

import pytest

from av_engine.daemon_common import _falsy, _truthy, allowlisted_env, first_subcommand
from av_engine.daemon_protocol import ProtocolError, decode_frame, encode_frame


def _outcome(buf):
    reader = io.BytesIO(bytes(buf)).read
    try:
        decode_frame(reader)
    except ProtocolError as exc:
        text = str(exc)
        return "oversize" if "too large" in text else "malformed" if "malformed" in text else "closed"
    return "ok"


def test_python_matches_the_lean_model():
    kinds = set()
    for index, case in enumerate(load_cases("daemon_protocol")["cases"]):
        g, want, kind = case["input"], case["expected"], case["kind"]
        kinds.add(kind)
        if kind == "frame":
            assert _outcome(g["buf"]) == want["outcome"], (index, g)
            if want["valid_json"]:
                assert list(encode_frame(json.loads(g["payload"]))) == want["frame"], (index, g)
        elif kind == "subcommand":
            assert first_subcommand(g["argv"]) == want["sub"], (index, g)
        elif kind == "flags":
            assert (_truthy(g["value"]), _falsy(g["value"])) == (want["truthy"], want["falsy"]), (index, g)
        elif kind == "allowlist":
            assert sorted(allowlisted_env({k: "v" for k in g["keys"]})) == sorted(want["kept"]), (index, g)
    assert kinds == {"frame", "subcommand", "flags", "allowlist"}


def test_every_outcome_is_exercised():
    outcomes = {c["expected"]["outcome"] for c in load_cases("daemon_protocol")["cases"] if c["kind"] == "frame"}
    assert outcomes == {"ok", "malformed", "closed", "oversize"}


def test_an_oversized_payload_is_refused_when_encoding():
    with pytest.raises(ProtocolError):
        encode_frame({"x": "a" * (8 * 1024 * 1024)})
