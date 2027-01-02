"""`av_server.authz` against its Lean model (formal/AetherVaultFormal/Authorize.lean)."""
from __future__ import annotations

from av_areas.system.service.formal import load_cases
from av_server import authz


def test_python_matches_the_lean_model():
    cases = load_cases("authorize")["cases"]
    assert len(cases) >= 500
    kinds = set()
    for index, case in enumerate(cases):
        g, want, kind = case["input"], case["expected"], case["kind"]
        kinds.add(kind)
        if kind == "has_scope":
            assert authz.has_scope(g["scopes"], g["required"]) == want["allowed"], (index, g)
        elif kind == "effective":
            got = set(authz.effective_scopes(g["role_scopes"], g["token_scopes"]))
            assert got == set(want["members"]), (index, g)
        elif kind == "can_grant":
            assert authz.can_grant(g["creator"], g["permissions"]) == want["allowed"], (index, g)
        elif kind == "unknown_scopes":
            assert authz.unknown_scopes(g["permissions"]) == sorted(set(want["unknown"])), (index, g)
        elif kind == "project_decision":
            assert authz.project_decision(g["caller"], g["project"], g["method"]) == want["decision"], (index, g)
        elif kind == "tenant_decision":
            assert (authz.tenant_decision(g["caller"], g["status"]) == "allow") == want["allowed"], (index, g)
        elif kind == "last_admin":
            assert authz.last_admin_blocks_delete(g["is_admin"], g["others"]) == want["blocks"], (index, g)
        elif kind == "read_only":
            assert authz.is_read_only(g["granted"], g["token_scopes"], g["strict"]) == want["read_only"], (index, g)
        elif kind == "role_name":
            assert authz.role_name_allowed(g["name"]) == want["allowed"], (index, g)
    assert kinds == {"has_scope", "effective", "can_grant", "unknown_scopes", "project_decision", "tenant_decision", "last_admin", "role_name", "read_only"}


def test_the_cases_cover_grants_and_refusals():
    cases = [c for c in load_cases("authorize")["cases"] if c["kind"] == "has_scope"]
    assert {c["expected"]["allowed"] for c in cases} == {True, False}
