# ruff: noqa: F811 -- pytest fixtures imported from other test modules
"""The registry as the authority of a cache fabric: joining, grants, the member list and who may do what."""
from __future__ import annotations

from av_driver.fabric import group
from av_engine import fabric as authority
from test_server import client, db, protected_token  # noqa: F401
from test_workload_tokens import push

from python.av_server import fabric_routes
from python.av_server import server as server_module


def test_the_registry_certifies_nodes_and_signs_grants(db):
    commit, digest = push(db, "proj-a", b"alpha")
    other, _ = push(db, "proj-b", b"beta")
    assert db.get("/api/health").json()["driver"]["fabric"] is True
    assert all(route.path.startswith("/api/fabric/") for route in fabric_routes.router.routes)
    key, public = authority.new_node_key()
    joined = db.post("/api/fabric/join", json={"name": "node1", "address": "10.0.0.1:1", "public_key": public})
    assert joined.status_code == 201, joined.text
    found = joined.json()
    assert found["members"][0]["fingerprint"] == authority.fingerprint(found["certificate"])
    assert db.post("/api/fabric/join", json={"name": "bad", "address": "x", "public_key": "junk"}).status_code == 422
    again = db.post("/api/fabric/join", json={"name": "node1", "address": "10.0.0.2:1", "public_key": public}).json()
    assert [m["address"] for m in again["members"]] == ["10.0.0.2:1"] and again["authority"] == found["authority"]

    beat = db.post("/api/fabric/heartbeat", json={"name": "node1", "address": "10.0.0.3:1"})
    assert beat.json()["members"][0]["silent_seconds"] == 0
    assert db.post("/api/fabric/heartbeat", json={"name": "ghost", "address": "x"}).status_code == 404

    grant = db.post("/api/fabric/grant", json={"project_id": "proj-a", "commit": commit}).json()
    assert authority.grant_is_signed(found["grant_key"], grant) and grant["expires"] - grant["issued"] == 900
    assert db.post("/api/fabric/grant", json={"project_id": "proj-a", "commit": other}).status_code == 404
    listed = db.get(f"/api/fabric/commits/{commit}", params={"project_id": "proj-a"}).json()
    assert digest in listed["objects"]
    assert db.get(f"/api/fabric/commits/{other}", params={"project_id": "proj-a"}).status_code == 404
    assert db.get("/api/fabric/commits/nonsense", params={"project_id": "proj-a"}).status_code == 404

    assert db.delete("/api/fabric/members/node1").json() == {"revoked": "node1"}
    assert db.delete("/api/fabric/members/ghost").status_code == 404
    assert db.get("/api/fabric/members").json()[0]["revoked"] is True
    assert db.post("/api/fabric/heartbeat", json={"name": "node1", "address": "x"}).status_code == 404


def test_only_an_admin_adds_and_revokes_nodes(db, protected_token):
    server_module._AUTH_USERS["reader"] = {"token": "read-only-token", "scopes": ["read"]}
    try:
        headers = {"Authorization": "Bearer read-only-token"}
        _, public = authority.new_node_key()
        body = {"name": "n", "address": "a:1", "public_key": public}
        assert db.post("/api/fabric/join", json=body, headers=headers).status_code == 403
        assert db.delete("/api/fabric/members/n", headers=headers).status_code == 403
        assert db.post("/api/fabric/join", json=body).status_code == 401
        assert db.get("/api/fabric/members").status_code == 401
    finally:
        server_module._AUTH_USERS.pop("reader", None)


def test_a_node_joins_and_reports_through_the_contract(db, monkeypatch, tmp_path):
    """`RegistryAuthority` against the real routes."""
    import requests

    from av_driver.fabric import client as fabric_client

    commit, digest = push(db, "proj-a", b"alpha")

    def request(method, url, json=None, headers=None, params=None, **_):
        return db.request(method, url.replace("http://127.0.0.1:9", ""), json=json, headers=headers, params=params)

    monkeypatch.setattr(requests, "request", request)
    monkeypatch.setenv("AV_DRIVER_HOME", str(tmp_path / "node-home"))
    state = group.join_registry("http://127.0.0.1:9", "node1", "127.0.0.1:47001")
    assert state["role"] == "registry" and group.node_identity().fingerprint == state["members"]["node1"]["fingerprint"]
    registry = fabric_client.authority(state)
    assert digest in registry.holds("proj-a", commit)
    assert authority.grant_is_signed(state["grant_key"], registry.grant("proj-a", commit))
    fabric_client.heartbeat()
    assert [m["state"] for m in group.members(group.load())] == ["alive"]
    registry.revoke("node1")
    assert db.get("/api/fabric/members").json()[0]["revoked"] is True


def test_a_reader_may_ask_for_a_grant_and_report_a_mount_but_not_move_a_node(db, monkeypatch):
    """A GPU node usually holds a read-only token."""
    commit, _ = push(db, "proj-a", b"alpha")
    assert db.put("/api/org-rules", json={"rules": {"driver": {"audit_mounts": True}}}).status_code == 200
    server_module._AUTH_USERS["reader"] = {"token": "read-only-token", "scopes": ["read"]}
    headers = {"Authorization": "Bearer read-only-token"}
    try:
        grant = db.post("/api/fabric/grant", json={"project_id": "proj-a", "commit": commit}, headers=headers)
        assert grant.status_code == 200, grant.text
        event = db.post("/api/driver/events", json={"event": "mount", "mount_id": "m1"}, headers=headers)
        assert event.status_code == 200 and event.json() == {"recorded": True}
        moved = db.post("/api/fabric/heartbeat", json={"name": "node1", "address": "evil:1"}, headers=headers)
        assert moved.status_code == 403
    finally:
        server_module._AUTH_USERS.pop("reader", None)
