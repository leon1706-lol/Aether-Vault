"""AV Driver workloads on the registry: exchange of a cluster token, what the credential may read (and nothing else),
profiles, the company's driver rules and audited mount events."""
# ruff: noqa: F811 -- pytest fixtures imported from other test modules
import hashlib
import json
import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

from test_accounts import sql  # noqa: F401
from test_server import _make_commit, client, db, protected_token, server_module, tenancy_enforced  # noqa: F401
from python.av_server import netguard, rate_limit, workload  # noqa: E402

ISSUER = "https://kubernetes.example"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
JWKS = {"keys": [{**json.loads(RSAAlgorithm.to_jwk(KEY.public_key())), "kid": "one"}]}


def cluster_token(namespace="ml", account="trainer", audience="aether-vault", issuer=ISSUER, ttl=600, key=KEY, **claims):
    body = {"iss": issuer, "aud": audience, "sub": f"system:serviceaccount:{namespace}:{account}",
            "exp": int(time.time()) + ttl, **claims}
    return jwt.encode(body, key, algorithm="RS256", headers={"kid": "one"})


def upload(db, data: bytes) -> str:
    digest = hashlib.sha256(data).hexdigest()
    assert db.post(f"/api/objects/{digest}", content=data).status_code in (200, 201)
    return digest


def push(db, project: str, data: bytes) -> tuple[str, str]:
    """One commit with one file in `project`; returns (commit, object)."""
    digest = upload(db, data)
    tree = {"w.bin": {"hash": digest, "size": len(data), "type": "blob", "layers": [], "chunks": []}}
    body = _make_commit(project + data.decode(), tree=tree, project_id=project, project_name=project)
    assert db.post("/api/commits", json=body).status_code == 201
    assert db.put(f"/api/refs/{project}/main", json={"commit_hash": body["hash"]}).status_code == 200
    return body["hash"], digest


@pytest.fixture
def cluster(db):
    first, second = push(db, "proj-a", b"alpha"), push(db, "proj-b", b"beta")
    made = db.post("/api/workload/issuers", json={"name": "prod", "issuer": ISSUER, "jwks": JWKS})
    assert made.status_code == 201 and made.json()["static_keys"]
    bound = db.post("/api/workload/bindings", json={"issuer": "prod", "namespace": "ml", "service_account": "trainer",
                                                    "project_id": "proj-a", "limits": {"cache_gb": 5}})
    assert bound.status_code == 201
    return db, first, second, bound.json()["id"]


def exchange(db, token, **body):
    return db.post("/api/workload/token", json={"token": token, **body})


def test_a_cluster_token_reads_its_own_project_and_nothing_else(cluster):
    db, (commit_a, object_a), (commit_b, object_b), binding = cluster
    answer = exchange(db, cluster_token()).json()
    assert answer["project_id"] == "proj-a" and 0 < answer["expires_in"] <= 600 and answer["limits"] == {"cache_gb": 5}
    auth = {"Authorization": f"Bearer {answer['token']}"}
    assert sql("SELECT token_hash FROM workload_tokens")[0][0] != answer["token"]
    assert [p["project_id"] for p in db.get("/api/projects", headers=auth).json()["projects"]] == ["proj-a"]
    assert db.get("/api/refs/proj-a/main", headers=auth).json()["commit_hash"] == commit_a
    assert db.get("/api/refs", params={"project_id": "proj-a"}, headers=auth).status_code == 200
    assert db.get(f"/api/commits/{commit_a}", headers=auth).status_code == 200
    got = db.get(f"/api/objects/{object_a}", headers={**auth, "X-AV-Commit": commit_a})
    assert got.status_code == 200 and got.content == b"alpha"
    assert db.head(f"/api/objects/{object_a}", headers={**auth, "X-AV-Commit": commit_a}).status_code == 200
    seen = db.get("/api/driver/policy", headers=auth)
    assert seen.status_code == 200, seen.text
    refused = [
        db.get("/api/refs/proj-b/main", headers=auth),
        db.get("/api/refs", params={"project_id": "proj-b"}, headers=auth),
        db.get(f"/api/commits/{commit_b}", headers=auth),
        db.get(f"/api/commits/{'0' * 64}", headers=auth),
        db.get(f"/api/objects/{object_a}", headers=auth),  # no commit named
        db.get(f"/api/objects/{object_b}", headers={**auth, "X-AV-Commit": commit_a}),  # not in that commit
        db.get(f"/api/objects/{object_b}", headers={**auth, "X-AV-Commit": commit_b}),  # another project's commit
        db.get("/api/sync/refs", headers=auth),
        db.get("/api/commits", headers=auth),
        db.post(f"/api/objects/{object_a}", content=b"alpha", headers=auth),
        db.put("/api/refs/proj-a/main", json={"commit_hash": commit_b}, headers=auth),
        db.post("/api/driver/events", json={"event": "mount"}, headers=auth),
    ]
    assert [r.status_code for r in refused] == [403] * len(refused)
    assert sql("SELECT count(*) FROM audit_log WHERE action = 'workload.denied'")[0][0] == len(refused)
    assert db.delete(f"/api/workload/bindings/{binding}").status_code == 200  # its credentials end with it
    server_module.AV_API_TOKEN = "protected"
    try:
        assert db.get(f"/api/commits/{commit_a}", headers=auth).status_code == 401
    finally:
        server_module.AV_API_TOKEN = ""


def test_what_the_exchange_refuses(cluster):
    db, *_ = cluster
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    for token in (cluster_token(audience="else"), cluster_token(ttl=-120), cluster_token(issuer="https://other.example"),
                  cluster_token(key=other), cluster_token(namespace="kube-system"), cluster_token(account="default"),
                  cluster_token(sub="user:someone"), "nonsense", "a" * 20000, 5):
        assert exchange(db, token).status_code == 401
    assert exchange(db, cluster_token(), project_id="proj-b").status_code == 401
    assert db.post("/api/workload/bindings", json={"issuer": "prod", "namespace": "ml", "service_account": "trainer",
                                                   "project_id": "proj-b"}).status_code == 201
    assert exchange(db, cluster_token()).status_code == 401  # two projects: one must be named
    assert exchange(db, cluster_token(), project_id="proj-b").json()["project_id"] == "proj-b"
    sql("UPDATE workload_tokens SET expires_at = now() - interval '1 day'")
    assert exchange(db, cluster_token(), project_id="proj-a").status_code == 200
    assert sql("SELECT count(*) FROM workload_tokens")[0][0] == 1  # expired ones are removed


def test_managing_issuers_bindings_and_profiles(cluster):
    db, _a, _b, binding = cluster
    assert [i["name"] for i in db.get("/api/workload/issuers").json()] == ["prod"]
    assert db.get("/api/workload/bindings").json()[0]["id"] == binding
    wrong = [
        ({"name": "prod", "issuer": ISSUER}, 409), ({"issuer": ISSUER}, 422), ({"name": "x y", "issuer": ISSUER}, 422),
        ({"name": "x", "issuer": ISSUER, "jwks": {"keys": []}}, 422), ({"name": "x", "issuer": ISSUER, "jwks_uri": {"a": 1}}, 422),
    ]
    assert [db.post("/api/workload/issuers", json=body).status_code for body, _ in wrong] == [s for _, s in wrong]
    base = {"issuer": "prod", "namespace": "ml", "service_account": "trainer", "project_id": "proj-a"}
    assert db.post("/api/workload/bindings", json=base).status_code == 409
    assert db.post("/api/workload/bindings", json={**base, "issuer": "none"}).status_code == 404
    assert db.post("/api/workload/bindings", json={**base, "project_id": "none"}).status_code == 404
    assert db.post("/api/workload/bindings", json={**base, "namespace": "n2", "limits": [1]}).status_code == 422
    assert db.delete("/api/workload/bindings/none").status_code == 404
    profile = {"project_id": "proj-a", "refs": ["main"], "limits": {"bandwidth_mbps": 100}}
    assert db.put("/api/driver/profiles/train", json=profile).status_code == 200
    assert db.put("/api/driver/profiles/train", json={**profile, "mode": "overlay"}).status_code == 200
    assert db.get("/api/driver/profiles").json() == [{"name": "train", "project_id": "proj-a", "refs": ["main"],
                                                      "mode": "overlay", "limits": {"bandwidth_mbps": 100}}]
    for bad in ({**profile, "mode": "commit"}, {**profile, "refs": []}, {**profile, "limits": 1}):
        assert db.put("/api/driver/profiles/train", json=bad).status_code == 422
    assert db.delete("/api/driver/profiles/train").status_code == 200
    assert db.delete("/api/driver/profiles/train").status_code == 404
    assert db.delete("/api/workload/issuers/prod").status_code == 200
    assert db.get("/api/workload/bindings").json() == []
    assert db.delete("/api/workload/issuers/prod").status_code == 404


def test_only_an_admin_manages_workloads(db, protected_token):
    server_module._AUTH_USERS["reader"] = {"token": "read-only-token", "scopes": ["read"]}
    try:
        auth = {"Authorization": "Bearer read-only-token"}
        assert db.get("/api/workload/issuers", headers=auth).status_code == 403
        assert db.get("/api/workload/issuers").status_code == 401
    finally:
        del server_module._AUTH_USERS["reader"]


def test_mounts_are_recorded_only_when_the_company_asks(db):
    event = {"event": "mount", "mount_id": "m1", "project_id": "p", "commit": "c", "mode": "read-only"}
    assert db.post("/api/driver/events", json=event).json() == {"recorded": False}
    assert db.get("/api/driver/mounts").json() == [] and db.get("/api/driver/policy").json() == {"policy": None}
    rules = {"driver": {"audit_mounts": True, "modes": ["read-only"], "signed_only": 1, "cache_gb": 50, "bandwidth_mbps": 200}}
    assert db.put("/api/org-rules", json={"rules": rules}).status_code == 200
    assert db.get("/api/driver/policy").json()["policy"]["signed_only"] is True
    for bad in ({"modes": []}, {"modes": ["x"]}, {"cache_gb": 0}, {"cache_gb": True}, {"other": 1}, []):
        assert db.put("/api/org-rules", json={"rules": {"driver": bad}}).status_code == 422
    assert db.post("/api/driver/events", json={**event, "event": "nothing"}).status_code == 422
    assert db.post("/api/driver/events", json=event).json() == {"recorded": True}
    assert db.post("/api/driver/events", json={**event, "mount_id": "m2", "event": "denied"}).json()["recorded"]
    assert [m["mount_id"] for m in db.get("/api/driver/mounts").json()] == ["m1"]
    assert db.post("/api/driver/events", json={**event, "event": "unmount"}).json()["recorded"]
    assert db.get("/api/driver/mounts").json() == []


def test_keys_are_fetched_through_the_guard_or_from_allowed_hosts(monkeypatch):
    import asyncio

    import httpx

    from python.av_server.models import DBWorkloadIssuer

    asked = []

    def answer(url):
        asked.append(url)
        body = {"jwks_uri": "https://keys.example/jwks"} if url.endswith("openid-configuration") else JWKS
        return httpx.Response(200, json=body, request=httpx.Request("GET", url))

    class Guarded:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return None

        async def get(self, url):
            return answer(url)

    class Direct(Guarded):
        def __init__(self, **kwargs):
            pass

    workload._keys.clear()
    monkeypatch.setattr(netguard, "GuardedClient", Guarded)
    issuer = DBWorkloadIssuer(issuer=ISSUER + "/", audience="aether-vault", jwks=None, jwks_uri=None)
    assert asyncio.run(workload._jwks_of(issuer)) == JWKS and asyncio.run(workload._jwks_of(issuer)) == JWKS
    assert asked == [ISSUER + "/.well-known/openid-configuration", "https://keys.example/jwks"]
    workload._keys.clear()
    monkeypatch.setenv("AV_WORKLOAD_ISSUER_ALLOW", "kubernetes.default.svc")
    monkeypatch.setattr(httpx, "AsyncClient", Direct)
    inside = DBWorkloadIssuer(issuer="x", audience="a", jwks=None, jwks_uri="https://kubernetes.default.svc/keys")
    assert asyncio.run(workload._jwks_of(inside)) == JWKS and asked[-1] == "https://kubernetes.default.svc/keys"
    workload._keys.clear()

    async def claims():
        monkeypatch.setenv("AV_WORKLOAD_ISSUER_ALLOW", "")
        monkeypatch.undo()
        private = DBWorkloadIssuer(issuer=ISSUER, audience="aether-vault", jwks=None, jwks_uri="http://10.0.0.1/keys")
        return await workload._claims(cluster_token(), private)

    assert asyncio.run(claims()) is None  # a private address that was not allowed is never asked


def test_the_contract_speaks_to_the_driver_routes(db, monkeypatch):
    """`RemoteRepository` against the real routes: rules, reports, signature check and the workload's commit header."""
    from av_sdk import storage

    class Client:
        server_url, _timeout, session = "", 5, db

        def get_commit(self, commit_hash):
            return db.get(f"/api/commits/{commit_hash}").json() if commit_hash != "0" * 64 else None

        def close(self):
            pass

    monkeypatch.setattr(db, "headers", db.headers.copy())
    real_get, real_post = db.get, db.post
    monkeypatch.setattr(db, "get", lambda url, **kw: real_get(url, **{k: v for k, v in kw.items() if k != "timeout"}))
    monkeypatch.setattr(db, "post", lambda url, **kw: real_post(url, **{k: v for k, v in kw.items() if k != "timeout"}))
    commit, _object = push(db, "proj-a", b"alpha")
    remote = storage.RemoteRepository(Client(), {"project_id": "proj-a"}, {})
    assert remote.driver_policy() == {} and remote.driver_event({"event": "mount"}) is False
    assert remote.commit_signed(commit) is False and remote.commit_signed("0" * 64) is False
    assert db.put("/api/org-rules", json={"rules": {"driver": {"audit_mounts": True}}}).status_code == 200
    assert remote.driver_policy() == {"audit_mounts": True} and remote.driver_event({"event": "mount"}) is True
    db.headers["Authorization"] = "Bearer avw_token"
    workload_side = storage.RemoteRepository(Client(), {"project_id": "proj-a"}, {})
    db.headers.pop("Authorization")
    workload_side.resolve(commit, allow_unverified=True)
    assert db.headers["X-AV-Commit"] == commit


def test_suspended_tenants_expired_credentials_and_other_tenants(cluster):
    from sqlalchemy import update

    from python.av_server.database import system_session_factory
    from python.av_server.models import DBTenant, DBWorkloadBinding, DBWorkloadIssuer, DBWorkloadToken, utcnow_naive

    db, _a, _b, binding = cluster
    token = exchange(db, cluster_token()).json()["token"]
    auth = {"Authorization": f"Bearer {token}"}
    other = "11111111-2222-3333-4444-555555555555"

    def change(*statements, add=None):
        async def run():
            async with system_session_factory() as session:
                session.info["bypass_rls"] = True
                if add is not None and await session.get(DBTenant, add.id) is None:
                    session.add(add)
                    await session.flush()
                for statement in statements:
                    await session.execute(statement)
                await session.commit()

        db.portal.call(run)

    change(add=DBTenant(id=other, slug="other", name="other", status="suspended"))
    change(update(DBTenant).where(DBTenant.id == other).values(status="suspended"))  # the row may be from an earlier run
    change(update(DBWorkloadToken).values(tenant_id=other), update(DBWorkloadBinding).values(tenant_id=other))
    assert db.get("/api/projects", headers=auth).status_code == 401
    assert exchange(db, cluster_token()).status_code == 401
    change(update(DBTenant).where(DBTenant.id == other).values(status="active"))
    assert db.get("/api/driver/policy", headers=auth).status_code == 200
    change(update(DBWorkloadToken).values(expires_at=utcnow_naive()))
    assert db.get("/api/driver/policy", headers=auth).status_code == 401
    # what belongs to another tenant is not listed for this one
    change(update(DBWorkloadIssuer).values(tenant_id=other))
    assert db.get("/api/workload/issuers").json() == [] and db.get("/api/workload/bindings").json() == []
    assert db.delete(f"/api/workload/bindings/{binding}").status_code == 404


def test_exchanges_are_limited_for_each_client_without_any_setting(db, monkeypatch):
    assert workload._limiter._limits["workload"].max_requests == 300
    monkeypatch.setattr(workload, "_limiter", rate_limit.WindowRateLimiter({"workload": rate_limit.parse_limit("2/minute")}))
    answers = [db.post("/api/workload/token", json={"token": "no", "project_id": "p"}) for _ in range(3)]
    assert [a.status_code for a in answers] == [401, 401, 429] and int(answers[-1].headers["Retry-After"]) > 0


def test_only_object_ids_count_as_held_by_a_commit():
    """A layer or file name that looks like a hash opens nothing."""
    from python.av_server import workload

    named, held, piece, listed = ("1" * 64), ("2" * 64), ("3" * 64), ("4" * 64)
    found: set[str] = set()
    workload._collect({named: {"hash": held, "blocks": listed, "layers": [{"name": named, "hash": piece}], "type": named},
                       "bad": {"hash": "not-an-id"}}, found)
    assert found == {held, piece, listed}
