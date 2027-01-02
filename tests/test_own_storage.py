"""A workspace's own bucket. The routes run against an in-memory bucket everywhere; the S3 and Azure clients run
against real emulators when AV_TEST_S3_ENDPOINT / AV_TEST_AZURE_CONNECTION point at one (CI starts both)."""
# ruff: noqa: F811 -- pytest fixtures imported from other test modules
import hashlib
import os
import time
import uuid

import pytest
from click.testing import CliRunner

from test_server import _make_commit, client, db, server_module, tenancy_enforced  # noqa: F401
from test_trash import P, av, repo  # noqa: F401
from test_accounts import sql  # noqa: F401
from test_trial_and_jobs import on_clock  # noqa: F401
from python.av_cli.main import cli  # noqa: E402
from python.av_server import backends, edition, own_storage  # noqa: E402

CONFIG = {"bucket": "b", "access_key_id": "id", "secret_access_key": "very-secret"}


class Bucket:
    """The five calls, on a dict."""

    def __init__(self):
        self.files, self.broken, self.cold, self.ready = {}, set(), set(), False

    def _check(self, name):
        if name in self.broken:
            raise backends.BackendError(f"{name} failed")

    def put(self, sha256, path):
        self._check("put")
        self.files[sha256] = path.read_bytes() + (b"!" if "corrupt" in self.broken else b"")

    def open(self, sha256, start=0, length=None):
        self._check("open")
        data = self.files[sha256]
        yield data[start:None if length is None else start + length]

    def stat(self, sha256):
        return len(self.files[sha256]) if sha256 in self.files else None

    def delete(self, sha256):
        self._check("delete")
        self.files.pop(sha256, None)

    def cool(self, sha256):
        self._check("cool")
        self.cold.add(sha256)

    def restore(self, sha256):
        if self.ready:
            self.cold.discard(sha256)
        return sha256 not in self.cold

    def list(self):
        return [] if "list" in self.broken else [(k, len(v)) for k, v in self.files.items()]


@pytest.fixture
def bucket(monkeypatch):
    held = Bucket()
    monkeypatch.setenv("AV_SECRET_KEY", "k" * 32)
    monkeypatch.setenv("AV_CAS_ISOLATION", "isolated")  # read by the connect check; the server keeps its own
    monkeypatch.setattr(backends, "remote", lambda kind, config, tenant: held)
    monkeypatch.setattr(backends, "endpoint_of", lambda kind, config, backend: config.get("endpoint_url"))
    own_storage._clients.clear()
    yield held
    own_storage._clients.clear()


def upload(db, data: bytes) -> str:
    sha256 = hashlib.sha256(data).hexdigest()
    answer = db.post(f"/api/objects/{sha256}", content=data)
    assert answer.status_code in (201, 409), answer.text
    return sha256


def connect(db, **extra):
    return db.post("/api/storage/connect", json={"kind": "s3", "config": {**CONFIG, **extra}})


def on_disk(sha256):
    return server_module.storage.get_object_path(sha256) is not None


def fetched(db, sha256, **headers):
    return db.get(f"/api/objects/{sha256}", headers=headers)


def test_connect_checks_first_and_hides_the_keys(db, bucket, monkeypatch):
    assert db.get("/api/storage").json()["backend"] is None
    for bad in ({"kind": "ftp", "config": {}}, {"kind": "s3", "config": {"bucket": "b"}},
                {"kind": "s3", "config": {**CONFIG, "nope": "1"}}, {"kind": "s3", "config": {**CONFIG, "region": 3}}):
        assert db.post("/api/storage/connect", json=bad).status_code == 422, bad
    for problem in ("put", "corrupt", "list"):
        bucket.broken = {problem}
        assert connect(db).status_code == 422, problem
    bucket.broken = set()
    monkeypatch.setattr(edition, "block_private_urls", lambda: True)
    assert connect(db, endpoint_url="http://127.0.0.1:9").status_code == 422
    monkeypatch.setattr(edition, "block_private_urls", lambda: False)
    assert db.post("/api/storage/test").status_code == 404
    assert db.post("/api/storage/disconnect").status_code == 404
    assert db.post("/api/storage/migrate", json={}).status_code == 404
    shown = connect(db).json()
    assert shown["bucket"] == "b" and "very-secret" not in str(shown) and "secret_access_key" not in shown
    stored = sql("SELECT config::text FROM storage_backends")[0][0]
    assert "very-secret" not in stored and bucket.files == {}
    assert db.post("/api/storage/test").status_code == 200
    bucket.broken = {"open"}
    assert db.post("/api/storage/test").status_code == 422
    monkeypatch.delenv("AV_SECRET_KEY")
    assert connect(db).status_code == 409


def test_shared_storage_with_several_tenants_is_refused(db, bucket, monkeypatch):
    monkeypatch.delenv("AV_CAS_ISOLATION")
    sql("INSERT INTO tenants (id, name, slug, status, created_at) VALUES "
        "('t-two', 'two', 'two-own-storage', 'active', now()) ON CONFLICT DO NOTHING")
    assert "several tenants" in connect(db).json()["detail"]
    sql("DELETE FROM tenants WHERE id = 't-two'")


def test_uploads_go_to_the_bucket_and_come_back(db, bucket):
    before = upload(db, b"was here before" * 100)
    connect(db)
    data = bytes(range(256)) * 10
    bucket.broken = {"put"}
    sha256 = hashlib.sha256(data).hexdigest()
    assert db.post(f"/api/objects/{sha256}", content=data).status_code == 502
    assert not on_disk(sha256) and db.head(f"/api/objects/{sha256}").status_code == 404
    bucket.broken = set()
    upload(db, data)
    assert not on_disk(sha256) and bucket.files[sha256] == data
    assert db.head(f"/api/objects/{sha256}").headers["content-length"] == str(len(data))
    assert fetched(db, sha256).content == data
    for wanted, expected in (("bytes=10-19", data[10:20]), ("bytes=2550-", data[2550:]), ("bytes=-5", data[-5:]),
                             ("bytes=0-99999", data)):
        part = fetched(db, sha256, range=wanted)
        assert part.status_code == 206 and part.content == expected, wanted
    assert fetched(db, sha256, range="bytes=9999-").status_code == 416
    assert fetched(db, sha256, range="items=1").status_code == 200
    assert fetched(db, "0" * 64).status_code == 404
    batch = db.post("/api/sync/batch-download", json=[sha256, before, "0" * 64]).content
    assert data in batch and b"was here before" in batch
    db.post("/api/storage/disconnect")
    after = upload(db, b"after disconnect")
    assert on_disk(after) and fetched(db, sha256).content == data


def test_moving_there_and_back(db, bucket):
    files = {upload(db, bytes([n]) * 2000): bytes([n]) * 2000 for n in range(3)}
    connect(db)
    bucket.broken = {"put"}
    first = db.post("/api/storage/migrate", json={"limit": 2}).json()
    assert first["moved"] == 0 and len(first["failed"]) == 2 and first["remaining"] == 1
    bucket.broken = {"corrupt"}
    assert "does not match" in db.post("/api/storage/migrate", json={}).json()["failed"][0]["reason"]
    assert all(on_disk(h) for h in files)  # nothing goes before the new copy was checked
    bucket.files, bucket.broken = {}, set()
    done = db.post("/api/storage/migrate", json={}).json()
    assert done == {"moved": 3, "failed": [], "remaining": 0}
    assert not any(on_disk(h) for h in files) and bucket.files == files
    assert db.get("/api/storage").json()["in_buckets"] == 3
    assert sql("SELECT bytes FROM tenant_usage")[0][0] == 0
    for bad in ({"to": "moon"}, {"limit": 0}):
        assert db.post("/api/storage/migrate", json=bad).status_code == 422
    bucket.broken = {"delete"}  # a copy that cannot be removed stays behind, the move still counts
    back = db.post("/api/storage/migrate", json={"to": "local"}).json()
    assert back["moved"] == 3 and all(fetched(db, h).content == data for h, data in files.items())
    assert all(on_disk(h) for h in files) and sql("SELECT bytes FROM tenant_usage")[0][0] == 6000
    bucket.broken = set()
    assert db.post("/api/storage/migrate", json={"keep_old": True}).json()["moved"] == 3
    assert all(on_disk(h) for h in files)


def test_garbage_collection_removes_bucket_copies(db, bucket):
    connect(db)
    sha256 = upload(db, b"nobody refers to me")
    sql("UPDATE objects SET created_at = now() - interval '30 days'")
    bucket.broken = {"delete"}
    assert db.post("/api/admin/gc").status_code == 200
    assert len(sql("SELECT 1 FROM object_locations")) == 1  # tried again next time
    bucket.broken = set()
    upload(db, b"nobody refers to me")
    sql("UPDATE objects SET created_at = now() - interval '30 days'")
    assert db.post("/api/admin/gc").status_code == 200
    assert sha256 not in bucket.files and sql("SELECT 1 FROM object_locations") == []


def test_a_published_policy_is_read_from_the_bucket(db, bucket):
    import asyncio

    connect(db)
    sha256 = upload(db, b'{"improver_policies": {}}')
    missing = upload(db, b"not json")

    async def read(what):
        async with server_module.async_session_factory() as session:
            return await server_module._read_cas_json(session, what, None)

    assert db.portal.call(read, sha256) == {"improver_policies": {}}
    assert db.portal.call(read, missing) is None and db.portal.call(read, None) is None
    bucket.broken = {"open"}
    assert db.portal.call(read, sha256) is None
    assert asyncio


def test_the_commands(db, bucket, repo, monkeypatch):
    sha256 = upload(db, b"x" * 100)
    av("storage", "connect", "s3", "--bucket", "b", code=15)
    result = CliRunner().invoke(cli, ["storage", "connect", "s3", "--bucket", "b"], input="id\nsecret\n")
    assert result.exit_code == 0, result.output
    monkeypatch.setenv("AV_STORAGE_CONNECTION_STRING", "cs")
    assert av("storage", "connect", "azure", "--container", "c")["data"]["kind"] == "azure"
    assert "azure c" in CliRunner().invoke(cli, ["storage", "status"]).output
    av("storage", "test")
    bucket.broken = {"put"}
    assert "could not be moved" in av("storage", "migrate", code=15)["error"]["message"]
    bucket.broken = set()
    assert "moved 1" in CliRunner().invoke(cli, ["storage", "migrate", "--batch", "1"]).output
    assert av("storage", "status")["data"]["in_buckets"] == 1
    assert "still in the bucket" in CliRunner().invoke(cli, ["storage", "disconnect"]).output
    assert av("storage", "migrate", "--to", "local")["data"]["moved"] == 1 and on_disk(sha256)
    av("storage", "test", code=15)


def test_only_unneeded_file_data_goes_cold_and_comes_back(db, bucket, repo):
    assert db.post("/api/storage/cold", json={"after_days": 1}).status_code == 404
    connect(db)
    old, new, loose = (upload(db, t * 300) for t in (b"old model ", b"new model ", b"policy pack "))
    parent = None
    for seed, sha256 in (("one", old), ("two", new)):
        body = _make_commit(seed, project_id=P, tree={"m.bin": {"hash": sha256, "size": 3000, "type": "artifact"}},
                            parents=[parent] if parent else [])
        assert db.post("/api/commits", json=body).status_code == 201
        parent = body["hash"]
    assert db.put(f"/api/refs/{P}/main", json={"commit_hash": parent}).status_code == 200
    assert on_clock(db, lambda s, now: own_storage.cool_down(s, now), days=10) == 0  # off by default
    for bad in (0, "x", True):
        assert db.post("/api/storage/cold", json={"after_days": bad}).status_code == 422
    assert db.post("/api/storage/cold", json={"after_days": 7}).json()["cold_after_days"] == 7
    run = lambda days: on_clock(db, lambda s, now: own_storage.cool_down(s, now), days=days)  # noqa: E731
    assert run(1) == 0
    bucket.broken = {"cool"}
    assert run(10) == 0
    bucket.broken = set()
    assert run(10) == 1 and bucket.cold == {old} and run(10) == 0
    refused = fetched(db, old)
    assert refused.status_code == 503 and refused.json()["detail"]["error"] == "restoring"
    assert refused.headers["retry-after"] == "3600"
    batch = db.post("/api/sync/batch-download", json=[old, new]).content
    assert b"new model" in batch and b"old model" not in batch
    failed = db.post("/api/storage/migrate", json={"to": "local"}).json()["failed"]
    assert "cold storage" in failed[0]["reason"]
    bucket.ready = True
    assert fetched(db, old).content == b"old model " * 300
    assert db.post("/api/storage/cold", json={"after_days": None}).json()["cold_after_days"] is None
    assert av("storage", "cold", "--after", "30")["data"]["cold_after_days"] == 30
    assert "off" in CliRunner().invoke(cli, ["storage", "cold", "--off"]).output
    av("storage", "cold", code=15)


def test_the_client_says_when_a_file_is_being_restored(tmp_path, capsys, monkeypatch):
    from python.av_engine.client import VaultClient

    class Answer:
        status_code, detail = 503, {"error": "restoring", "retry_after": 3600}

        def json(self):
            return {"detail": self.detail}

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    client_ = VaultClient("http://127.0.0.1:9")
    monkeypatch.setattr(client_.session, "get", lambda *a, **k: Answer())
    assert client_.download_object("a" * 64, tmp_path / "f") is False
    assert "try again in about 60 minutes" in capsys.readouterr().err
    for detail in ({"error": "other"}, "text"):
        Answer.detail = detail
        assert client_.download_object("a" * 64, tmp_path / "f") is False
    assert capsys.readouterr().err == ""


# --- the real clients -------------------------------------------------------------------------------

def _s3_config():
    endpoint = os.environ.get("AV_TEST_S3_ENDPOINT")
    if not endpoint:
        pytest.skip("set AV_TEST_S3_ENDPOINT to an S3 emulator")
    import boto3

    keys = {"access_key_id": os.environ.get("AV_TEST_S3_KEY", "testkey"),
            "secret_access_key": os.environ.get("AV_TEST_S3_SECRET", "testsecret123")}
    name = f"av-{uuid.uuid4().hex[:12]}"
    boto3.client("s3", endpoint_url=endpoint, region_name="us-east-1", aws_access_key_id=keys["access_key_id"],
                 aws_secret_access_key=keys["secret_access_key"]).create_bucket(Bucket=name)
    return {"bucket": name, "endpoint_url": endpoint, "region": "us-east-1", "prefix": "av", **keys}


def _azure_config():
    connection = os.environ.get("AV_TEST_AZURE_CONNECTION")
    if not connection:
        pytest.skip("set AV_TEST_AZURE_CONNECTION to an Azurite connection string")
    from azure.storage.blob import BlobServiceClient

    name = f"av-{uuid.uuid4().hex[:12]}"
    BlobServiceClient.from_connection_string(connection).create_container(name)
    return {"container": name, "connection_string": connection, "prefix": "av"}


@pytest.mark.parametrize("kind, make", [("s3", _s3_config), ("azure", _azure_config)])
def test_the_real_client_keeps_bytes_whole(tmp_path, kind, make):
    config = make()
    own_storage.probe(kind, config, "tenant-1")
    store = backends.remote(kind, config, "tenant-1")
    data = os.urandom(3 * 1024 * 1024 + 7)
    sha256 = hashlib.sha256(data).hexdigest()
    (tmp_path / "f").write_bytes(data)
    assert store.stat(sha256) is None
    store.put(sha256, tmp_path / "f")
    assert store.stat(sha256) == len(data) and b"".join(store.open(sha256)) == data
    assert b"".join(store.open(sha256, 100, 50)) == data[100:150]
    assert b"".join(store.open(sha256, len(data) - 3)) == data[-3:]
    assert list(store.list()) == [(sha256, len(data))]
    assert list(backends.remote(kind, config, "tenant-2").list()) == []
    assert store.restore(sha256) is True  # still warm
    store.cool(sha256)
    for _ in range(50):  # the emulators restore at once or within a moment
        if store.restore(sha256):
            break
        time.sleep(0.2)
    assert b"".join(store.open(sha256)) == data
    store.delete(sha256)
    store.delete(sha256)
    assert store.stat(sha256) is None
    with pytest.raises(backends.BackendError):
        list(store.open(sha256))
    with pytest.raises(backends.BackendError):
        store.stat("../x")
    broken = backends.remote(kind, {**config, "bucket": "no-such-bucket-here", "container": "no-such-container"}, "t")
    for call in (lambda: broken.put(sha256, tmp_path / "f"), lambda: list(broken.list())):
        with pytest.raises(backends.BackendError):
            call()


def test_failure_reasons_are_fixed_strings_never_the_exception_text():
    from python.av_server import backends, own_storage

    assert own_storage.failure_reason(own_storage.ColdStorageRestoreStarted()) == "it is in cold storage; a restore was started"
    assert own_storage.failure_reason(backends.BackendError("AccessDenied arn:aws:secret")) == "storage backend error"
    assert own_storage.failure_reason(own_storage.HashMismatch("the new copy does not match its hash")) == "a copy does not match its hash; nothing was removed"
    assert own_storage.failure_reason(OSError("/srv/data/leak")) == "i/o error"
