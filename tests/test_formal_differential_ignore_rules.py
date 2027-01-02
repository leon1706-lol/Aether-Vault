"""The gitignore engine in `core` against its Lean model (formal/AetherVaultFormal/IgnoreRules.lean)."""
from __future__ import annotations

from av_areas.system.service.formal import load_cases
from av_cli import core


def test_python_matches_the_lean_model():
    cases = load_cases("ignore_rules")["cases"]
    kinds = set()
    for index, case in enumerate(cases):
        g, want, kind = case["input"], case["expected"], case["kind"]
        kinds.add(kind)
        if kind == "ignored":
            rules = core._parse_gitignore_lines(g["lines"])
            assert len(rules) == want["rules"], (index, g)
            assert core._is_gitignored(g["rel"], g["name"], g["is_dir"], rules) == want["ignored"], (index, g)
        elif kind == "fnmatch":
            assert core._fn_match(g["name"], g["pattern"]) == want["matches"], (index, g)
        elif kind == "segments":
            assert core._glob_segments_match(g["pattern"], g["path"]) == want["matches"], (index, g)
        elif kind == "strip":
            assert core._strip_ignore_trailing_spaces(g["line"]) == want["stripped"], (index, g)
    assert kinds == {"ignored", "fnmatch", "segments", "strip"}


def test_the_cases_cover_ignored_and_kept_paths():
    cases = [c for c in load_cases("ignore_rules")["cases"] if c["kind"] == "ignored"]
    assert {c["expected"]["ignored"] for c in cases} == {True, False}
