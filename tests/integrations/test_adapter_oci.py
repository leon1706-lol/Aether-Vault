"""The OCI source against a small registry served here (token and Basic sign-in), and against a real `registry:2` when
AV_TEST_OCI gives its address (host:port)."""
import base64
import hashlib
import json
import os
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest
import requests

from av_integrations import adapters
from av_integrations.adapters import oci as module
from av_integrations.adapters.oci import OciSource
from av_plugin_sdk.context import Connection, Context
from av_plugin_sdk.errors import AuthError, Damaged, NotFound
from av_plugin_sdk.testing import SourceConformance
from av_plugin_sdk.types import FileItem, Scope
from golden_case import Golden

WEIGHTS = bytes(range(256)) * 30
CONFIG = b'{"a":1}'


def sha(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def manifest(layers, **extra):
    return json.dumps({"schemaVersion": 2, "mediaType": "application/vnd.oci.image.manifest.v1+json",
                       "config": {"digest": sha(CONFIG), "size": len(CONFIG)}, "layers": layers, **extra}).encode()


def layer(data, title=None):
    entry = {"digest": sha(data), "size": len(data)}
    if title:
        entry["annotations"] = {"org.opencontainers.image.title": title}
    return entry


ONE = manifest([layer(WEIGHTS, "model.gguf"), layer(b"notes", "../evil"), layer(b"twin", "model.gguf")],
               annotations={"org.opencontainers.image.created": "2026-01-01T00:00:00Z"})
TWO = manifest([layer(b"notes"), layer(b"notes")])
INDEX = json.dumps({"schemaVersion": 2, "manifests": [{"digest": sha(ONE)}]}).encode()
BLOBS = {sha(d): d for d in (WEIGHTS, CONFIG, b"notes", b"twin")}


class Registry(BaseHTTPRequestHandler):
    manifests = {"v1": ONE, "v2": TWO, "all": INDEX, sha(ONE): ONE, sha(TWO): TWO}
    auth = ""  # "", "bearer" or "basic"
    ranges = True

    def log_message(self, *args):
        pass

    def send(self, status, data=b"", headers=()):
        self.send_response(status)
        for key, value in headers:
            self.send_header(key, str(value).replace("\r", "").replace("\n", ""))
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        url = urlsplit(self.path)
        given = self.headers.get("Authorization", "")
        host = self.headers["Host"]
        if url.path == "/token":
            query = parse_qs(url.query)
            assert query["scope"] == ["repository:team/model:pull"]
            if given and given != "Basic " + base64.b64encode(b"ann:pw").decode():
                return self.send(401)
            return self.send(200, json.dumps({"token": "t0k" if "none" not in query["service"] else ""}).encode())
        if type(self).auth == "bearer" and given != "Bearer t0k":
            challenge = f'Bearer realm="http://{host}/token",service="reg",scope="repository:team/model:pull"'
            return self.send(401, headers=[("WWW-Authenticate", challenge)])
        if type(self).auth == "basic" and given != "Basic " + base64.b64encode(b"ann:pw").decode():
            return self.send(401, headers=[("WWW-Authenticate", 'Basic realm="r"')])
        if url.path == "/v2/team/model/tags/list":
            return self.send(200, json.dumps({"tags": ["v2", "v1"]}).encode())
        kind, _, reference = url.path.removeprefix("/v2/team/model/").partition("/")
        reference = reference.replace("%3A", ":")
        if kind == "manifests" and reference in type(self).manifests:
            return self.send(200, type(self).manifests[reference])
        if kind == "blobs" and reference in BLOBS:
            start = self.headers.get("Range")
            if start and type(self).ranges:
                return self.send(206, BLOBS[reference][int(start[6:-1]):])
            return self.send(200, BLOBS[reference])
        self.send(404)


@pytest.fixture(scope="module")
def registry():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Registry)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


@pytest.fixture(autouse=True)
def _open_registry(monkeypatch):
    monkeypatch.setattr(Registry, "auth", "")
    monkeypatch.setattr(Registry, "ranges", True)


def context(secret=""):
    return Context(connection=Connection("c", "oci", "", secret, {"allow_private": "true", "plain_http": "true"}))


class TestConformance(Golden, SourceConformance):
    @pytest.fixture(autouse=True)
    def _sample(self, registry):
        self.host = registry

    def make_source(self, ctx):
        return OciSource(context())

    def location(self):
        return f"oci://{self.host}/team/model"


def open_at(registry, suffix="", secret="", scope=Scope()):
    source = OciSource(context(secret))
    return source, source.inspect(f"oci://{registry}/team/model{suffix}", scope)


def test_tags_files_and_names_that_are_not_trusted(registry):
    source, seen = open_at(registry)
    assert seen.revisions == 2 and set(seen.refs) == {"tags/v1", "tags/v2"}
    first, second = source.revisions(Scope())
    assert first.id == sha(ONE) and first.time == "2026-01-01T00:00:00Z" and first.extra["annotations"]
    files = {item.path: item for item in source.files(first.id)}
    assert set(files) == {"manifest.json", "config.json", "model.gguf", f"layers/{sha(b'notes')[7:]}",
                          f"layers/{sha(b'twin')[7:]}"}
    assert [i.path for i in source.files(second.id)] == ["manifest.json", "config.json", f"layers/{sha(b'notes')[7:]}"]
    assert source.open(files["model.gguf"], 10).read() == WEIGHTS[10:]
    assert source.open(files["manifest.json"], 2).read() == ONE[2:]
    Registry.ranges = False
    assert source.open(files["model.gguf"], 10).read() == WEIGHTS[10:]
    assert source.open(files["model.gguf"], 10**6).read() == b""
    assert [r.id for r in source.revisions(Scope(), after=first.id)] == [second.id]
    assert [r.id for r in source.revisions(Scope(since="2026-02-01"))] == [second.id]


def test_one_tag_one_digest_and_an_index(registry):
    source, seen = open_at(registry, ":v2")
    assert seen.revisions == 1 and seen.refs == ("tags/v2",)
    source, seen = open_at(registry, "@" + sha(ONE))
    assert seen.revisions == 1 and seen.refs == ()
    source, seen = open_at(registry, ":all")
    assert [r.id for r in source.revisions(Scope())] == [sha(ONE), sha(INDEX)]
    assert [w.code for w in seen.warnings] == ["index"]


def test_token_and_basic_sign_in(registry):
    for auth, secret in (("bearer", ""), ("bearer", "ann:pw"), ("basic", "ann:pw")):
        Registry.auth = auth
        _, seen = open_at(registry, "", secret)
        assert seen.revisions == 2
    for auth, secret in (("bearer", "ann:wrong"), ("basic", ""), ("basic", "ann:wrong")):
        Registry.auth = auth
        with pytest.raises(AuthError):
            open_at(registry, "", secret)
    source = OciSource(context())
    source.host = registry
    assert source._token("Digest x") is None and source._token("Bearer scope=x") is None
    with pytest.raises(AuthError, match="no token"):
        source._token(f'Bearer realm="http://{registry}/token",service="none",scope="repository:team/model:pull"')


def test_what_is_refused(registry, monkeypatch):
    assert OciSource().detect("oci://ghcr.io/a/b:1").platform == "oci" and adapters.create("oci").detect("s3://x/y") is None
    for bad in ("oci://host/Upper", "oci://host/a/../b", "nothing"):
        with pytest.raises(NotFound):
            OciSource().inspect(bad, Scope())
    with pytest.raises(NotFound):
        open_at(registry, ":missing")
    with pytest.raises(Damaged, match="does not match its digest"):
        monkeypatch.setitem(Registry.manifests, sha(b"other"), ONE)
        open_at(registry, "@" + sha(b"other"))
    for body, needle in ((b"[1]", "not a JSON object"), (json.dumps({"manifests": [{"digest": "x"}]}).encode(), "not a digest"),
                         (manifest([{"digest": "md5:1", "size": 1}]), "not a digest")):
        monkeypatch.setitem(Registry.manifests, "bad", body)
        with pytest.raises(Damaged, match=needle):
            open_at(registry, ":bad")
    monkeypatch.setattr(module, "MAX_MANIFESTS", 1)
    with pytest.raises(Damaged, match="too many"):
        open_at(registry)


def test_an_index_that_names_a_manifest_twice(registry, monkeypatch):
    twice = json.dumps({"manifests": [{"digest": sha(ONE)}, {"digest": sha(ONE)}]}).encode()
    monkeypatch.setitem(Registry.manifests, "twice", twice)
    source, seen = open_at(registry, ":twice")
    assert seen.revisions == 2


def test_against_a_real_registry():
    host = os.environ.get("AV_TEST_OCI")
    if not host:
        pytest.skip("AV_TEST_OCI is not set")
    name = f"team/m{uuid.uuid4().hex[:10]}"
    for data in (WEIGHTS, CONFIG):
        started = requests.post(f"http://{host}/v2/{name}/blobs/uploads/", timeout=30)
        where = started.headers["Location"]
        where = where if "://" in where else f"http://{host}{where}"
        requests.put(where, params={"digest": sha(data)}, data=data, timeout=30,
                     headers={"Content-Type": "application/octet-stream"}).raise_for_status()
    body = manifest([layer(WEIGHTS, "model.gguf")])
    requests.put(f"http://{host}/v2/{name}/manifests/v1", data=body, timeout=30,
                 headers={"Content-Type": "application/vnd.oci.image.manifest.v1+json"}).raise_for_status()
    source = OciSource(context())
    seen = source.inspect(f"oci://{host}/{name}", Scope())
    assert seen.revisions == 1 and seen.refs == ("tags/v1",)
    [revision] = source.revisions(Scope())
    files = {i.path: i for i in source.files(revision.id)}
    assert source.open(files["model.gguf"]).read() == WEIGHTS and source.open(files["model.gguf"], 100).read() == WEIGHTS[100:]
    assert isinstance(files["config.json"], FileItem)
