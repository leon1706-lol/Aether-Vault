"""Batched multi-object download: the server's framed stream, the client's verified parse and fallbacks, and the sync
layer's use of it for many small objects (and its per-object fallback for everything else)."""
import hashlib
import io
import os
import tempfile

import pytest

os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://av_user:av_pass@127.0.0.1:1/av_batch_never_connected")
os.environ.setdefault("AV_APP_DATABASE_URL", os.environ["DATABASE_URL"])
os.environ.setdefault("REDIS_URL", "redis://127.0.0.1:1/9")
os.environ.setdefault("AV_DATA_DIR", tempfile.mkdtemp(prefix="av-batch-"))
os.environ.setdefault("AV_WEBHOOK_RETRY_INTERVAL_SECS", "999999")

import requests  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import python.av_server.server as server_module  # noqa: E402
from python.av_engine import sync  # noqa: E402
from python.av_engine.client import VaultClient  # noqa: E402


def _frame(data: bytes, digest: str | None = None) -> bytes:
    return (digest or hashlib.sha256(data).hexdigest()).encode() + len(data).to_bytes(8, "big") + data


def _parse(body: bytes) -> dict[str, bytes]:
    out, pos = {}, 0
    while pos < len(body):
        digest, size = body[pos:pos + 64].decode(), int.from_bytes(body[pos + 64:pos + 72], "big")
        out[digest] = body[pos + 72:pos + 72 + size]
        pos += 72 + size
    return out


@pytest.fixture()
def api(monkeypatch):
    def unreachable():
        raise ConnectionRefusedError("database is down")

    # Files on disk are served without a database, also when one object is missing.
    monkeypatch.setattr(server_module.own_storage, "async_session_factory", unreachable)
    return TestClient(server_module.app)


def _store(data: bytes) -> str:
    digest = hashlib.sha256(data).hexdigest()
    path = server_module.storage._object_path(digest)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return digest


def test_server_streams_each_known_object_and_omits_unknown_ones(api):
    a, b = _store(b"alpha" * 10), _store(b"beta")
    gone = hashlib.sha256(b"never stored").hexdigest()
    resp = api.post("/api/sync/batch-download", json=[a, gone, b, a])
    assert resp.status_code == 200 and resp.headers["content-type"].startswith("application/x-av-object-stream")
    assert _parse(resp.content) == {a: b"alpha" * 10, b: b"beta"}


def test_server_refuses_bad_hashes_and_oversized_requests(api):
    assert api.post("/api/sync/batch-download", json=["../etc/passwd"]).status_code == 400
    too_many = [hashlib.sha256(str(i).encode()).hexdigest() for i in range(server_module.BATCH_DOWNLOAD_MAX_OBJECTS + 1)]
    assert api.post("/api/sync/batch-download", json=too_many).status_code == 400


class _Resp:
    def __init__(self, body: bytes, status: int = 200):
        self.status_code, self.raw = status, io.BytesIO(body)
        self.raw.read = lambda n, decode_content=True, _r=self.raw.read: _r(n)  # urllib3's signature

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _Session:
    def __init__(self, resp=None, error=None):
        self.resp, self.error, self.headers = resp, error, {}

    def post(self, url, **kw):
        if self.error:
            raise self.error
        return self.resp


def _client(resp=None, error=None):
    c = VaultClient("http://registry")
    c.session = _Session(resp, error)
    return c


def test_client_stores_verified_frames_under_their_destinations(tmp_path):
    x, y = b"one", b"two"
    items = {hashlib.sha256(x).hexdigest(): tmp_path / "o" / "x", hashlib.sha256(y).hexdigest(): tmp_path / "o" / "y"}
    got = _client(_Resp(_frame(x) + _frame(y))).download_objects_batch(items)
    assert got == set(items) and (tmp_path / "o" / "x").read_bytes() == x and (tmp_path / "o" / "y").read_bytes() == y
    assert not list((tmp_path / "o").glob("*.tmp.*"))


@pytest.mark.parametrize("body", [
    _frame(b"data", "0" * 64),                                  # frame whose bytes do not hash to its name
    _frame(b"data")[:-2],                                       # truncated payload
    b"x" * 10,                                                  # truncated header
    _frame(b"unrequested", hashlib.sha256(b"unrequested").hexdigest()),   # a hash nobody asked for
])
def test_client_stops_at_the_first_bad_frame_and_publishes_nothing_from_it(tmp_path, body):
    items = {hashlib.sha256(b"data").hexdigest(): tmp_path / "d"}
    assert _client(_Resp(body)).download_objects_batch(items) == set()
    assert not (tmp_path / "d").exists()


def test_client_falls_back_quietly_on_old_servers_errors_and_empty_requests(tmp_path):
    items = {hashlib.sha256(b"d").hexdigest(): tmp_path / "d"}
    assert _client(_Resp(b"", status=404)).download_objects_batch(items) == set()
    assert _client(error=requests.exceptions.ConnectionError("down")).download_objects_batch(items) == set()
    assert _client().download_objects_batch({}) == set()


class _BatchClient:
    def __init__(self, batch_result=None):
        self.batches, self.singles, self.batch_result = [], [], batch_result

    def download_objects_batch(self, items):
        self.batches.append(sorted(items))
        return set(items) if self.batch_result is None else self.batch_result

    def download_object(self, h, dest):
        self.singles.append(h)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"x")
        return True


def _wanted(n, size=10):
    return [(f"f{i}", hashlib.sha256(str(i).encode()).hexdigest(), size) for i in range(n)]


def test_many_small_objects_use_batches_and_nothing_falls_back(tmp_path):
    client, wanted = _BatchClient(), _wanted(sync._BATCH_MIN + 4)
    assert sync._fetch_small_in_batches(tmp_path, client, wanted) == {h for _, h, _ in wanted}
    assert len(client.batches) == 1 and client.singles == []


def test_batches_are_split_and_a_refusing_server_stops_batching(tmp_path):
    client, wanted = _BatchClient(), _wanted(sync._BATCH_REQUEST_OBJECTS + 5)
    assert len(sync._fetch_small_in_batches(tmp_path, client, wanted)) == len(wanted) and len(client.batches) == 2
    refusing = _BatchClient(batch_result=set())
    assert sync._fetch_small_in_batches(tmp_path, refusing, wanted) == set() and len(refusing.batches) == 1


def test_few_or_large_objects_and_clients_without_the_method_skip_batching(tmp_path):
    client = _BatchClient()
    assert sync._fetch_small_in_batches(tmp_path, client, _wanted(sync._BATCH_MIN - 1)) == set()
    assert sync._fetch_small_in_batches(tmp_path, client, _wanted(40, size=sync._BATCH_OBJECT_MAX_BYTES + 1)) == set()
    assert sync._fetch_small_in_batches(tmp_path, object(), _wanted(40)) == set()
    assert client.batches == []


def test_download_selected_objects_batches_small_ones_and_fetches_the_rest_one_by_one(tmp_path):
    selected = {f"f{i}": {"hash": hashlib.sha256(str(i).encode()).hexdigest(), "size": 10} for i in range(sync._BATCH_MIN)}
    selected["big"] = {"hash": hashlib.sha256(b"big").hexdigest(), "size": sync._BATCH_OBJECT_MAX_BYTES + 1}
    client = _BatchClient()
    result = sync.download_selected_objects(tmp_path, client, selected)
    assert len(result["fetched"]) == sync._BATCH_MIN + 1 and client.singles == [selected["big"]["hash"]]
    assert result["bytes"] == 10 * sync._BATCH_MIN + sync._BATCH_OBJECT_MAX_BYTES + 1
