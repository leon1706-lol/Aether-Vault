"""`docker_runtime` .env quoting against its Lean model."""
from __future__ import annotations

from av_areas.system.service.formal import load_cases
from av_cli.docker_runtime import _quote_env_value, _unquote_env_value


def test_python_matches_the_lean_model():
    cases = load_cases("env_quoting")["cases"]
    assert len(cases) >= 200
    for index, case in enumerate(cases):
        value = case["input"]["value"]
        assert _quote_env_value(value) == case["expected"]["quoted"], (index, value)
        assert _unquote_env_value(_quote_env_value(value)) == case["expected"]["roundtrip"] == value, (index, value)
