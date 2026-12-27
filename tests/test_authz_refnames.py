"""V1.9.0: the pure authorization rules and the shared ref-name rule."""
import pytest

from python.av_server import authz
from python.av_server.refnames import ref_name_problem


@pytest.mark.parametrize("name", ["main", "release/1.0", "v1.2.3", "a_b-c"])
def test_valid_ref_names(name):
    assert ref_name_problem(name) is None


@pytest.mark.parametrize("name", ["", "a..b", "/x", "x/", "a//b", ".hid", "a/.b", "x.lock", "a b", "a\b", "a\x01"])
def test_invalid_ref_names(name):
    assert ref_name_problem(name)


def test_scope_rules():
    assert authz.has_scope(None, "admin") and authz.has_scope(["*"], "admin")
    assert not authz.has_scope(["read"], "admin")
    assert authz.can_grant(["read", "review"], ["read"]) and not authz.can_grant(["read"], ["admin"])
    assert authz.unknown_scopes(["read", "bogus", "*"]) == ["*", "bogus"]
    assert not authz.is_read_only([], None) and authz.is_read_only([], None, strict=True)  # self-hosted keeps writing
    assert authz.effective_scopes(["read", "admin"], ["read", "x"]) == ["read"]


def test_tenant_and_project_decisions():
    assert authz.project_decision("t1", "t2", "GET") == "not_found"
    assert authz.project_decision("t1", "t2", "PUT") == "deny"
    assert authz.project_decision("t1", "t1", "PUT") == "allow"
    assert authz.tenant_decision("t1", "suspended") == "suspended"
    assert authz.tenant_decision(None, "suspended") == "allow"
    assert authz.last_admin_blocks_delete(True, 0) and not authz.last_admin_blocks_delete(True, 1)
    assert not authz.role_name_allowed("Owner") and authz.role_name_allowed("labeler")
