"""`av_server.audit` and `av_server.callers`: the one audit writer and the one answer to who is asking."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

pytest.importorskip("fastapi", reason="server extras not installed")

from fastapi import HTTPException  # noqa: E402

from av_server import audit, callers  # noqa: E402
from av_server.database import DEFAULT_TENANT_ID  # noqa: E402


class Db:
    def __init__(self):
        self.rows = []

    def add(self, row):
        self.rows.append(row)


def request(principal=None, scopes=None):
    return SimpleNamespace(state=SimpleNamespace(principal=principal, scopes=scopes))


def test_every_row_is_numbered_in_the_order_it_was_made_and_leaves_the_tenant_to_the_session():
    db = Db()
    audit.audit(db, "mia", "a.one", "t-1", {"k": 1}, 201, project_id="p")
    audit.request_audit(db, None, "a.two", "p")
    first, second = db.rows
    assert (first.username, first.action, first.tenant_id, first.project_id, first.details, first.status_code) == \
        ("mia", "a.one", "t-1", "p", {"k": 1}, 201)
    assert second.tenant_id is None and second.status_code is None
    assert first._chain_seq < second._chain_seq


def test_the_request_trail_can_be_switched_off_and_the_other_rows_cannot(monkeypatch):
    db = Db()
    monkeypatch.setattr(audit, "ENABLED", False)
    audit.request_audit(db, "mia", "commit.push", "p")
    assert db.rows == []
    audit.audit(db, "mia", "hold.set", "t-1")
    assert len(db.rows) == 1


def test_who_is_asking():
    assert callers.caller(request()) == (None, DEFAULT_TENANT_ID, "anonymous")
    signed = SimpleNamespace(tenant_id="t-1", username="mia")
    assert callers.caller(request(signed)) == (signed, "t-1", "mia")
    assert callers.tenant_and_name(request(signed)) == ("t-1", "mia")


def test_a_scope_that_is_not_held_is_refused():
    callers.require(request(), "admin")  # no scope list means anonymous mode
    callers.require(request(scopes=["*"]), "admin")
    with pytest.raises(HTTPException) as refused:
        callers.require(request(scopes=["read"]), "admin")
    assert refused.value.status_code == 403 and "scope_denied: admin" in refused.value.detail
