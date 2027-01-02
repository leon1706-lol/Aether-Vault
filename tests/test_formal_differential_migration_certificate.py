"""The manifest root and the certificate's result against the Lean models."""
from __future__ import annotations

from av_areas.system.service.formal import load_cases
from av_plugin_sdk import certificate
from python.av_integrations.rules.manifest import root


def test_migration_manifest():
    cases = load_cases("migration_manifest")["cases"]
    assert len(cases) >= 300
    for case in cases:
        leaves = case["input"]["leaves"]
        assert root(leaves, lambda a, b: f"({a},{b})", "-") == case["expected"]["root"], leaves


def test_migration_certificate():
    cases = load_cases("migration_certificate")["cases"]
    assert len(cases) >= 300
    for case in cases:
        given = case["input"]
        result = certificate.result_of([tuple(a) for a in given["answers"]], given["open"], given["exceptions"])
        assert (result == certificate.COMPLETE) == case["expected"]["complete"], given
