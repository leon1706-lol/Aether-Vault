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
def test_claim_processing_failures(identity_user, jit, suspended, code, monkeypatch):
    monkeypatch.setenv("AV_SSO_LINK_BY_EMAIL", "1")  # the suspended case links an existing account by its verified email
    provider = types.SimpleNamespace(id="p", tenant_id="t", config={"jit_provisioning": jit})
    if code == "identity_orphaned":
        session = Session(Result(types.SimpleNamespace(user_id="gone")), Result(None))
    elif code == "jit_disabled":
        session = Session(Result(None))
    else:
        user = DBUser(id="u", tenant_id="t", username="x", status="suspended")
        session = Session(Result(None), Result(user))
    with pytest.raises(sso_common.SsoProvisioningError) as raised:
        run(sso_common.upsert_user_from_claims(session, provider, "iss", "sub", "a@b.c", "A", None, email_verified=True))
    assert raised.value.code == code


def test_arrays_helpers_cover_scalars_and_non_numeric_inputs():
    np = pytest.importorskip("numpy")
    from python.av_engine.sci import arrays, formats

    assert arrays._num(object()) is None and arrays._num(float("nan")) is None and arrays._num("2") == 2.0
    scalar = arrays.describe(arrays._wrap(np.float64(3.0), "s"), stats=True)
    assert scalar["shape"] == [] and scalar["min"] == 3.0
    with pytest.raises(formats.SciError, match="not numeric"):
        arrays.compare(formats.ArrayRef("opaque", (2,), "object", None), np.array([1.0, 2.0]))
    stats = arrays.describe(arrays._wrap(np.array([np.nan, np.inf]), "v"), stats=True)
    assert stats["nan"] == 1 and stats["inf"] == 1


# ---- T21: an unverified email never creates or links an account ---------------------------

def _jit(session, email, verified):
    provider = types.SimpleNamespace(id="p", tenant_id="t", config={"jit_provisioning": True})
    return run(sso_common.upsert_user_from_claims(session, provider, "iss", "sub", email, "A", None, email_verified=verified))


def test_an_unverified_email_is_not_stored_and_never_looked_up():
    session = Session(Result(None))  # only the identity lookup: no email query may follow
    user = _jit(session, "victim@corp.test", False)
    assert user.email is None and user.username
    assert len(session.executed) == 1
    assert [type(r).__name__ for r in session.added] == ["DBUser", "DBUserIdentity"]


def test_a_verified_email_matching_an_existing_account_is_refused_without_the_opt_in(monkeypatch):
    monkeypatch.delenv("AV_SSO_LINK_BY_EMAIL", raising=False)
    existing = DBUser(id="u1", tenant_id="t", username="alice", email="alice@corp.test")
    with pytest.raises(sso_common.SsoProvisioningError) as raised:
        _jit(Session(Result(None), Result(existing)), "alice@corp.test", True)
    assert raised.value.code == "email_conflict"


def test_a_verified_email_links_only_with_the_explicit_opt_in(monkeypatch):
    monkeypatch.setenv("AV_SSO_LINK_BY_EMAIL", "1")
    existing = DBUser(id="u1", tenant_id="t", username="alice", email="alice@corp.test")
    session = Session(Result(None), Result(existing))
    assert _jit(session, "alice@corp.test", True) is existing
    assert [type(r).__name__ for r in session.added] == ["DBUserIdentity"]


def test_a_verified_new_email_creates_the_account_with_that_email():
    user = _jit(Session(Result(None), Result(None)), "new@corp.test", True)
    assert user.email == "new@corp.test"


# ---- T8 helpers: value encryption ---------------------------------------------------------

def test_value_encryption_round_trips_passes_plaintext_through_and_needs_the_key(monkeypatch):
    from python.av_server import sso_crypto

    monkeypatch.setenv("AV_SECRET_KEY", "k1")
    sealed = sso_crypto.encrypt_value("hunter2")
    assert sealed.startswith(sso_crypto.VALUE_PREFIX) and sso_crypto.encrypt_value(sealed) == sealed
    assert sso_crypto.decrypt_value(sealed) == "hunter2" and sso_crypto.decrypt_value("legacy") == "legacy"
    assert sso_crypto.decrypt_value(sso_crypto.encrypt_value("x", raw_key="other"), raw_key="other") == "x"
    monkeypatch.delenv("AV_SECRET_KEY")
    assert sso_crypto.encrypt_value("plain") == "plain"
    with pytest.raises(sso_crypto.SecretsUnavailable):
        sso_crypto.decrypt_value(sealed)
    monkeypatch.setattr(sso_crypto, "_fernet", lambda: None)
    assert sso_crypto.encrypt_value("plain", raw_key="k") == "plain"
