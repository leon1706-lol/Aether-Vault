# ruff: noqa: F811
"""SCIM 2.0 over a real TCP connection to a real server process, replaying the call sequences Okta and Entra send.

The in-process tests (tests/test_server_scim.py) cover each route; this proves the same flows over the wire
(content types, auth header, pagination, deactivate-then-delete) against `uvicorn` as an operator would run it.

    docker compose up -d db redis
    AV_LIVE_IDP_URL=unused pytest tests/live_idp/test_scim_live.py -m live_idp
"""
import json
import os
import socket
import subprocess
import sys
import time
import uuid
from pathlib import Path

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_server import AV_TEST_DATABASE_URL, AV_TEST_REDIS_URL, client, db, server_module  # noqa: E402,F401

ROOT = Path(__file__).resolve().parents[2]
TOKEN = "scim-live-token-12345"
H = {"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/scim+json", "Accept": "application/scim+json"}
pytestmark = [pytest.mark.live_idp, pytest.mark.skipif(not os.environ.get("AV_LIVE_IDP_URL"), reason="set AV_LIVE_IDP_URL to run the live-IdP suite")]


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture
def scim(db, tmp_path):
    """A real server process on a free port, sharing the test database (truncated by the `db` fixture afterwards)."""
    port = free_port()
    env = {**os.environ, "DATABASE_URL": AV_TEST_DATABASE_URL, "REDIS_URL": AV_TEST_REDIS_URL, "AV_DATA_DIR": str(tmp_path),
           "AV_AUTH_USERS": json.dumps({"okta": TOKEN}), "PYTHONPATH": str(ROOT / "python") + os.pathsep + str(ROOT)}
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "python.av_server.server:app", "--host", "127.0.0.1",
                             "--port", str(port), "--log-level", "warning"], cwd=ROOT, env=env)
    base = f"http://127.0.0.1:{port}"
    try:
        for _ in range(120):
            try:
                if requests.get(f"{base}/api/health", timeout=1).status_code == 200:
                    break
            except requests.RequestException:
                time.sleep(0.5)
        else:
            raise AssertionError("the server process did not come up")
        yield base
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            proc.kill()


def name(prefix):
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


def test_the_okta_provisioning_sequence_over_the_wire(scim):
    user_name = name("okta")
    found = requests.get(f"{scim}/scim/v2/Users", params={"filter": f'userName eq "{user_name}"'}, headers=H, timeout=20)
    assert found.status_code == 200 and found.json()["totalResults"] == 0
    assert found.headers["content-type"].startswith(("application/scim+json", "application/json"))

    body = {"schemas": ["urn:ietf:params:scim:schemas:core:2.0:User"], "userName": user_name, "externalId": name("ext"),
            "displayName": "Okta Dee", "emails": [{"value": f"{user_name}@example.test", "primary": True}], "active": True}
    created = requests.post(f"{scim}/scim/v2/Users", data=json.dumps(body), headers=H, timeout=20)
    assert created.status_code == 201, created.text
    uid = created.json()["id"]
    assert requests.post(f"{scim}/scim/v2/Users", data=json.dumps(body), headers=H, timeout=20).status_code == 409  # a retry converges

    replaced = requests.put(f"{scim}/scim/v2/Users/{uid}", data=json.dumps({**body, "displayName": "Okta Dee 2"}), headers=H, timeout=20)
    assert replaced.status_code == 200 and replaced.json()["displayName"] == "Okta Dee 2"
    for query in (f'externalId eq "{body["externalId"]}"', f'emails.value eq "{user_name}@example.test"', f'userName eq "{user_name}"'):
        hit = requests.get(f"{scim}/scim/v2/Users", params={"filter": query}, headers=H, timeout=20).json()
        assert hit["totalResults"] == 1 and hit["Resources"][0]["id"] == uid

    off = requests.patch(f"{scim}/scim/v2/Users/{uid}", headers=H, timeout=20, data=json.dumps({
        "schemas": ["urn:ietf:params:scim:api:messages:2.0:PatchOp"], "Operations": [{"op": "Replace", "path": "active", "value": False}]}))
    assert off.status_code == 200 and off.json()["active"] is False
    on = requests.patch(f"{scim}/scim/v2/Users/{uid}", headers=H, timeout=20, data=json.dumps({
        "Operations": [{"op": "replace", "value": {"active": True}}]}))
    assert on.json()["active"] is True

    gone = requests.delete(f"{scim}/scim/v2/Users/{uid}", headers=H, timeout=20)
    assert gone.status_code == 204 and gone.content == b""  # a 204 carries no body, or a real HTTP client sees a broken response
    after = requests.get(f"{scim}/scim/v2/Users/{uid}", headers=H, timeout=20)  # a DELETE suspends, keeping audit history
    assert after.status_code == 200 and after.json()["active"] is False


def test_the_entra_group_sync_sequence_over_the_wire(scim):
    users = [requests.post(f"{scim}/scim/v2/Users", data=json.dumps({"userName": name("entra")}), headers=H, timeout=20).json()["id"]
             for _ in range(3)]
    group = requests.post(f"{scim}/scim/v2/Groups", headers=H, timeout=20,
                          data=json.dumps({"displayName": name("ml-team"), "members": [{"value": users[0]}]}))
    assert group.status_code == 201, group.text
    gid = group.json()["id"]

    def members():
        return sorted(m["value"] for m in requests.get(f"{scim}/scim/v2/Groups/{gid}", headers=H, timeout=20).json().get("members", []))

    assert members() == [users[0]]
    requests.patch(f"{scim}/scim/v2/Groups/{gid}", headers=H, timeout=20, data=json.dumps({
        "Operations": [{"op": "add", "path": "members", "value": [{"value": users[1]}, {"value": users[2]}]}]}))
    assert members() == sorted(users)
    requests.patch(f"{scim}/scim/v2/Groups/{gid}", headers=H, timeout=20, data=json.dumps({
        "Operations": [{"op": "remove", "path": "members", "value": [{"value": users[1]}]}]}))
    assert members() == sorted([users[0], users[2]])
    requests.put(f"{scim}/scim/v2/Groups/{gid}", headers=H, timeout=20, data=json.dumps({"displayName": name("renamed"), "members": [{"value": users[1]}]}))
    assert members() == [users[1]]
    removed = requests.delete(f"{scim}/scim/v2/Groups/{gid}", headers=H, timeout=20)
    assert removed.status_code == 204 and removed.content == b""
    assert requests.get(f"{scim}/scim/v2/Groups/{gid}", headers=H, timeout=20).status_code == 404


def test_listing_pages_and_filters_are_consistent_over_the_wire(scim):
    prefix = name("page")
    for index in range(5):
        requests.post(f"{scim}/scim/v2/Users", data=json.dumps({"userName": f"{prefix}-{index}"}), headers=H, timeout=20)
    seen, start = [], 1
    while True:
        page = requests.get(f"{scim}/scim/v2/Users", params={"startIndex": start, "count": 2}, headers=H, timeout=20).json()
        seen += [r["userName"] for r in page["Resources"]]
        if len(page["Resources"]) < 2:
            break
        start += 2
    assert sorted(n for n in seen if n.startswith(prefix)) == [f"{prefix}-{i}" for i in range(5)]
    bad = requests.get(f"{scim}/scim/v2/Users", params={"filter": "nonsense"}, headers=H, timeout=20)
    assert bad.status_code == 400 and bad.json().get("scimType") == "invalidFilter"


def test_a_wrong_or_missing_token_is_refused_and_provisions_nothing(scim):
    body = json.dumps({"userName": name("nope")})
    assert requests.post(f"{scim}/scim/v2/Users", data=body, headers={**H, "Authorization": "Bearer wrong"}, timeout=20).status_code in (401, 403)
    anonymous = {k: v for k, v in H.items() if k != "Authorization"}
    assert requests.post(f"{scim}/scim/v2/Users", data=body, headers=anonymous, timeout=20).status_code in (401, 403)
    assert requests.get(f"{scim}/scim/v2/Users", headers=H, timeout=20).json()["totalResults"] == 0
