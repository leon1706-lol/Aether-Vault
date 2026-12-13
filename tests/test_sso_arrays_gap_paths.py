"""sso_common provisioning branches (scripted session) and array helper edge cases."""
import asyncio
import types

import pytest

from python.av_server import sso_common
from python.av_server.models import DBGroup, DBRole, DBUser


class Result:
    def __init__(self, value=None, rows=None):
        self.value, self.rows = value, rows or []

    def scalar_one_or_none(self):
        return self.value

    def all(self):
        return self.rows


class Session:
    """Answers execute() calls in order; records added rows and executed statements."""

    def __init__(self, *results):
        self.results, self.added, self.executed = list(results), [], []

    async def execute(self, stmt):
        self.executed.append(stmt)
        return self.results.pop(0) if self.results else Result()

    def add(self, row):
        self.added.append(row)

    async def flush(self):
        for row in self.added:
            if getattr(row, "id", None) is None:
                row.id = f"id-{len(self.added)}"


def run(coro):
    return asyncio.run(coro)


def test_a_tenant_role_shadows_the_builtin_one():
    role = DBRole(tenant_id="t", name="reviewer", permissions=["read"])
    assert run(sso_common._resolve_role_by_name(Session(Result(role)), "t", "reviewer")) is role


def test_group_sync_drops_stale_memberships_and_skips_unknown_roles():
    provider = types.SimpleNamespace(id="p", config={"group_role_map": {"admins": "ghost"}})
    user = DBUser(id="u", tenant_id="t", username="x")
    stale = DBGroup(id="old", tenant_id="t", name="gone")
    session = Session(Result(rows=[("old",)]), Result(None), Result(None), Result(None))
    run(sso_common.sync_groups_and_role_bindings(session, provider, user, ["admins"]))
    assert any("DELETE" in str(s) for s in session.executed)
    assert [type(r).__name__ for r in session.added] == ["DBGroup", "DBGroupMember"]
    assert stale.name == "gone"


@pytest.mark.parametrize("identity_user,jit,suspended,code", [
    (None, False, False, "identity_orphaned"),
    ("none-needed", False, False, "jit_disabled"),
    ("existing", True, True, "user_suspended"),
])
def test_claim_processing_failures(identity_user, jit, suspended, code):
    provider = types.SimpleNamespace(id="p", tenant_id="t", config={"jit_provisioning": jit})
    if code == "identity_orphaned":
        session = Session(Result(types.SimpleNamespace(user_id="gone")), Result(None))
    elif code == "jit_disabled":
        session = Session(Result(None))
    else:
        user = DBUser(id="u", tenant_id="t", username="x", status="suspended")
        session = Session(Result(None), Result(user))
    with pytest.raises(sso_common.SsoProvisioningError) as raised:
        run(sso_common.upsert_user_from_claims(session, provider, "iss", "sub", "a@b.c", "A", None))
    assert raised.value.code == code


def test_arrays_helpers_cover_scalars_and_non_numeric_inputs():
    np = pytest.importorskip("numpy")
    from python.av_cli.sci import arrays, formats

    assert arrays._num(object()) is None and arrays._num(float("nan")) is None and arrays._num("2") == 2.0
    scalar = arrays.describe(arrays._wrap(np.float64(3.0), "s"), stats=True)
    assert scalar["shape"] == [] and scalar["min"] == 3.0
    with pytest.raises(formats.SciError, match="not numeric"):
        arrays.compare(formats.ArrayRef("opaque", (2,), "object", None), np.array([1.0, 2.0]))
    stats = arrays.describe(arrays._wrap(np.array([np.nan, np.inf]), "v"), stats=True)
    assert stats["nan"] == 1 and stats["inf"] == 1
