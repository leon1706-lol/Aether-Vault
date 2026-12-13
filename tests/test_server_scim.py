# ruff: noqa: F811
"""SCIM 2.0 provisioning routes against the live test database."""
import sys
import uuid
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_server import client, db, scoped_users, server_module  # noqa: E402,F401

H = {"Authorization": "Bearer trainer-token-12345"}
READER = {"Authorization": "Bearer reader-token-12345"}


def _name(prefix):
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


def _user(db, name=None, **extra):
    body = {"userName": name or _name("u"), "displayName": "Dee",
            "emails": [{"value": f"{uuid.uuid4().hex[:8]}@x.io", "primary": True}],
            "externalId": _name("ext"), **extra}
    resp = db.post("/scim/v2/Users", json=body, headers=H)
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_discovery_endpoints(db, scoped_users):
    assert db.get("/scim/v2/ServiceProviderConfig", headers=H).json()["patch"]["supported"] is True
    types = db.get("/scim/v2/ResourceTypes", headers=H).json()
    assert {r["id"] for r in types["Resources"]} == {"User", "Group"}
    assert db.get("/scim/v2/Schemas", headers=H).json()["totalResults"] == 2


def test_scim_scope_is_required(db, scoped_users):
    assert db.get("/scim/v2/Users", headers=READER).status_code == 403


def test_user_lifecycle(db, scoped_users):
    created = _user(db)
    uid = created["id"]
    assert created["active"] is True and created["emails"][0]["value"].endswith("@x.io")
    assert db.post("/scim/v2/Users", json={"userName": created["userName"]}, headers=H).status_code == 409
    assert db.post("/scim/v2/Users", json={}, headers=H).status_code == 400
    assert db.get(f"/scim/v2/Users/{uid}", headers=H).json()["userName"] == created["userName"]
    assert db.get("/scim/v2/Users/missing", headers=H).status_code == 404

    replaced = db.put(f"/scim/v2/Users/{uid}", headers=H, json={
        "userName": created["userName"], "displayName": "New", "emails": [{"value": f"{uuid.uuid4().hex[:8]}@n.io"}],
        "externalId": "ext2", "active": True})
    assert replaced.json()["displayName"] == "New" and replaced.json()["externalId"] == "ext2"
    assert db.put("/scim/v2/Users/missing", json={}, headers=H).status_code == 404

    patched = db.patch(f"/scim/v2/Users/{uid}", headers=H, json={"Operations": [
        {"op": "replace", "path": "displayName", "value": "P"},
        {"op": "replace", "path": "userName", "value": created["userName"]},
        {"op": "replace", "path": "externalId", "value": "e3"},
        {"op": "replace", "value": {"displayName": "Q", "externalId": "e4", "emails": [{"value": f"{uuid.uuid4().hex[:8]}@q.io"}]}},
        {"op": "replace", "path": "active", "value": False}]})
    body = patched.json()
    assert body["displayName"] == "Q" and body["externalId"] == "e4" and body["active"] is False
    again = db.patch(f"/scim/v2/Users/{uid}", headers=H,
                     json={"Operations": [{"op": "replace", "value": {"active": True}}]})
    assert again.json()["active"] is True
    assert db.patch("/scim/v2/Users/missing", json={}, headers=H).status_code == 404

    assert db.delete(f"/scim/v2/Users/{uid}", headers=H).status_code == 204
    assert db.get(f"/scim/v2/Users/{uid}", headers=H).json()["active"] is False
    assert db.delete("/scim/v2/Users/missing", headers=H).status_code == 404


def test_user_list_and_filters(db, scoped_users):
    made = _user(db)
    by_name = db.get("/scim/v2/Users", headers=H, params={"filter": f'userName eq "{made["userName"]}"'}).json()
    assert by_name["totalResults"] == 1
    by_ext = db.get("/scim/v2/Users", headers=H, params={"filter": f'externalId eq "{made["externalId"]}"'}).json()
    assert by_ext["Resources"][0]["id"] == made["id"]
    by_mail = db.get("/scim/v2/Users", headers=H, params={"filter": f'emails.value eq "{made["emails"][0]["value"]}"'}).json()
    assert by_mail["totalResults"] >= 1
    assert db.get("/scim/v2/Users", headers=H, params={"filter": 'nickname eq "x"'}).status_code == 400
    assert db.get("/scim/v2/Users", headers=H, params={"filter": "garbage"}).status_code == 400
    page = db.get("/scim/v2/Users", headers=H, params={"count": 1, "startIndex": 1}).json()
    assert page["itemsPerPage"] == 1


def test_group_lifecycle(db, scoped_users):
    a, b = _user(db), _user(db)
    name = _name("g")
    created = db.post("/scim/v2/Groups", headers=H, json={
        "displayName": name, "externalId": "gx", "members": [{"value": a["id"]}]})
    assert created.status_code == 201
    gid = created.json()["id"]
    assert [m["value"] for m in created.json()["members"]] == [a["id"]]
    assert db.post("/scim/v2/Groups", json={"displayName": name}, headers=H).status_code == 409
    assert db.post("/scim/v2/Groups", json={}, headers=H).status_code == 400
    assert db.get(f"/scim/v2/Groups/{gid}", headers=H).json()["displayName"] == name
    assert db.get("/scim/v2/Groups/missing", headers=H).status_code == 404

    added = db.patch(f"/scim/v2/Groups/{gid}", headers=H, json={"Operations": [
        {"op": "add", "path": "members", "value": [{"value": b["id"]}, {"value": a["id"]}]},
        {"op": "replace", "path": "displayName", "value": name + "-r"},
        {"op": "replace", "path": "other", "value": 1}]})
    assert {m["value"] for m in added.json()["members"]} == {a["id"], b["id"]}
    assert added.json()["displayName"] == name + "-r"
    removed = db.patch(f"/scim/v2/Groups/{gid}", headers=H, json={"Operations": [
        {"op": "remove", "path": "members", "value": [{"value": a["id"]}]}]})
    assert [m["value"] for m in removed.json()["members"]] == [b["id"]]
    swapped = db.patch(f"/scim/v2/Groups/{gid}", headers=H, json={"Operations": [
        {"op": "replace", "path": "members", "value": [{"value": a["id"]}]}]})
    assert [m["value"] for m in swapped.json()["members"]] == [a["id"]]
    assert db.patch("/scim/v2/Groups/missing", json={}, headers=H).status_code == 404

    replaced = db.put(f"/scim/v2/Groups/{gid}", headers=H, json={
        "displayName": name + "-p", "externalId": "g2", "members": [{"value": b["id"]}]})
    assert replaced.json()["displayName"] == name + "-p"
    assert db.put("/scim/v2/Groups/missing", json={}, headers=H).status_code == 404

    listed = db.get("/scim/v2/Groups", headers=H, params={"filter": f'displayName eq "{name}-p"'}).json()
    assert listed["totalResults"] == 1 and listed["Resources"][0]["members"]
    assert db.get("/scim/v2/Groups", headers=H, params={"filter": 'externalId eq "g2"'}).json()["totalResults"] >= 1
    assert db.get("/scim/v2/Groups", headers=H, params={"filter": 'foo eq "x"'}).status_code == 400
    assert db.get("/scim/v2/Groups", headers=H, params={"filter": "bad"}).status_code == 400

    assert db.delete(f"/scim/v2/Groups/{gid}", headers=H).status_code == 204
    assert db.get(f"/scim/v2/Groups/{gid}", headers=H).status_code == 404
    assert db.delete("/scim/v2/Groups/missing", headers=H).status_code == 404
