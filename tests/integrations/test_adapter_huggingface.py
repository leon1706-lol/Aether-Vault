"""The Hugging Face source against a small local Hub (answers shaped like the real ones), its cache layout, and once
against the real public Hub."""
import hashlib
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlsplit

import pytest
import requests

from av_integrations import adapters
from av_integrations.adapters.huggingface import HuggingFaceSource, parse
from av_plugin_sdk.context import Connection, Context
from av_plugin_sdk.errors import Damaged, NotFound
from av_plugin_sdk.testing import SourceConformance
from av_plugin_sdk.types import FileItem, Scope
from golden_case import Golden


def blob_id(data):
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


C1, C2, C3 = "1" * 40, "2" * 40, "3" * 40
WEIGHTS = bytes(range(256)) * 20
TREES = {C1: {"README.md": b"card"}, C2: {"README.md": b"card v2", "model/w.bin": WEIGHTS},
         C3: {"README.md": b"card", "extra.txt": b"side"}}
COMMITS = {"main": [C2, C1], "side": [C3, C1], "v1": [C1]}


def commit(identifier):
    return {"id": identifier, "title": f"commit {identifier[0]}", "message": "body" if identifier == C2 else "",
            "authors": [{"user": "ann"}] + ([{"user": "bo"}] if identifier == C2 else []),
            "date": f"2026-01-0{identifier[0]}T00:00:00.000Z"}


class Hub(BaseHTTPRequestHandler):
    info = {"private": False, "gated": False, "cardData": {"license": "mit"}}
    ranges = True
    seen: list = []

    def log_message(self, *args):
        pass

    def send(self, status, body, headers=()):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
        for key, value in headers:
            self.send_header(key, str(value).replace("\r", "").replace("\n", ""))
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        url = urlsplit(self.path)
        parts = [unquote(p) for p in url.path.strip("/").split("/")]
        type(self).seen.append((url.path, self.headers.get("Authorization")))
        if parts[0] == "api" and parts[2:4] == ["ann", "tiny"]:
            what, rest = parts[4], parts[5:]
            if what == "revision":
                return self.send(200, type(self).info)
            if what == "refs":
                return self.send(200, {"branches": [{"name": "main"}, {"name": "side"}], "tags": [{"name": "v1"}]})
            if what == "commits":
                history = COMMITS.get(rest[0]) or [rest[0]]
                if rest[0] == "main" and not url.query:  # two pages
                    link = f'<http://{self.headers["Host"]}{url.path}?p=1>; rel="next"'
                    return self.send(200, [commit(history[0])], [("Link", link)])
                return self.send(200, [commit(c) for c in (history[1:] if url.query else history)])
            if what == "tree":
                tree = TREES[rest[0]]
                entries = [{"type": "directory", "path": "model", "oid": "0" * 40, "size": 0}]
                for path, data in tree.items():
                    entry = {"type": "file", "path": path, "oid": blob_id(data), "size": len(data)}
                    if path.endswith(".bin"):
                        entry.update(size=130, lfs={"oid": hashlib.sha256(data).hexdigest(), "size": len(data)})
                    entries.append(entry)
                return self.send(200, entries)
        if "resolve" in parts:
            at = parts.index("resolve")
            data = TREES[parts[at + 1]]["/".join(parts[at + 2:])]
            start = self.headers.get("Range")
            if start and type(self).ranges:
                return self.send(206, data[int(start[6:-1]):])
            return self.send(200, data)
        self.send(404, {"error": "no"})


@pytest.fixture(scope="module")
def hub():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Hub)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def context(url, secret=""):
    return Context(connection=Connection("c", "huggingface", url, secret, {"allow_private": "true"}))


class TestConformance(Golden, SourceConformance):
    @pytest.fixture(autouse=True)
    def _sample(self, hub):
        self.url = hub

    def make_source(self, ctx):
        return HuggingFaceSource(context(self.url))

    def location(self):
        return "hf://ann/tiny"


def source(hub, location="hf://ann/tiny", scope=Scope(), secret=""):
    found = HuggingFaceSource(context(hub, secret))
    return found, found.inspect(location, scope)


def test_history_refs_files_and_sign_in(hub):
    Hub.seen.clear()
    found, seen = source(hub, secret="hf_secret")
    assert seen.revisions == 3 and seen.details == {"private": False, "gated": False, "license": "mit"}
    assert seen.warnings == () and set(seen.refs) == {"heads/main", "heads/side", "tags/v1"}
    assert {auth for _, auth in Hub.seen} == {"Bearer hf_secret"}
    revisions = {r.id: r for r in found.revisions(Scope())}
    assert revisions[C2].parents == (C1,) and revisions[C3].parents == (C1,) and revisions[C1].parents == ()
    assert revisions[C2].message == "commit 2\n\nbody" and revisions[C2].author.name == "ann"
    assert revisions[C2].extra == {"authors": ["ann", "bo"]}
    assert [r.id for r in found.revisions(Scope(history=False))] == [C3]
    assert [r.id for r in found.revisions(Scope(since="2026-01-02"))] == [C2, C3]
    weights = next(i for i in found.files(C2) if i.path == "model/w.bin")
    assert weights.size == len(WEIGHTS) and weights.hashes == {"sha256": hashlib.sha256(WEIGHTS).hexdigest()}
    assert found.open(weights, 100).read() == WEIGHTS[100:]
    Hub.ranges = False
    try:
        assert found.open(weights, 100).read() == WEIGHTS[100:] and found.open(weights, 10**6).read() == b""
    finally:
        Hub.ranges = True
    with pytest.raises(NotFound):
        source(hub, "hf://ann/other")


def test_one_revision_datasets_and_warnings(hub):
    found, seen = source(hub, "hf://ann/tiny@side")
    assert [r.id for r in found.revisions(Scope())] == [C1, C3] and seen.refs == ("heads/side",)
    found, seen = source(hub, f"hf://ann/tiny@{C2}")
    assert [r.id for r in found.revisions(Scope())] == [C2] and seen.refs == ()
    Hub.info = {"gated": "auto"}
    try:
        found, seen = source(hub, "hf://datasets/ann/tiny")
        assert [w.code for w in seen.warnings] == ["gated", "no-license"]
        assert found.open(FileItem("README.md", 4, key=f"{C1}/README.md")).read() == b"card"
        assert any(path.startswith("/datasets/ann/tiny/resolve/") for path, _ in Hub.seen)
    finally:
        Hub.info = {"private": False, "gated": False, "cardData": {"license": "mit"}}


def test_a_listing_that_leads_out_or_a_looping_history_is_refused(hub, monkeypatch):
    monkeypatch.setitem(TREES, C3, {"../x": b"1"})
    found, _ = source(hub, "hf://ann/tiny@main")
    with pytest.raises(Damaged, match="leads out"):
        list(found.files(C3))
    monkeypatch.setitem(COMMITS, "main", [C2, C1, C2])
    with pytest.raises(Damaged, match="not consistent"):
        source(hub)


def test_addresses():
    assert parse("hf://ann/tiny") == ("models", "ann/tiny", "") and parse("hf://gpt2") == ("models", "gpt2", "")
    assert parse("hf://spaces/ann/app@v1") == ("spaces", "ann/app", "v1")
    assert parse("https://huggingface.co/datasets/ann/d/tree/dev") == ("datasets", "ann/d", "dev")
    for no in ("s3://b/k", "hf://a/b/c", "hf://..", "https://example.invalid/a/b"):
        assert parse(no) is None
    assert adapters.create("huggingface").detect("hf://ann/tiny").platform == "huggingface"
    assert adapters.create("huggingface").detect("C:/nothing") is None
    with pytest.raises(NotFound, match="not a Hugging Face"):
        HuggingFaceSource().inspect("nothing", Scope())


@pytest.fixture
def cache(tmp_path):
    root = tmp_path / "models--ann--tiny"
    (root / "blobs").mkdir(parents=True)
    (root / "refs").mkdir()
    (root / "refs" / "main").write_text(C2, encoding="utf-8")
    digest = hashlib.sha256(WEIGHTS).hexdigest()
    (root / "blobs" / digest).write_bytes(WEIGHTS)
    snapshot = root / "snapshots" / C2
    (snapshot / "sub").mkdir(parents=True)
    (snapshot / "sub" / "config.json").write_text("{}", encoding="utf-8")
    try:
        os.symlink(root / "blobs" / digest, snapshot / "w.bin")
    except OSError:
        (snapshot / "w.bin").write_bytes(WEIGHTS)  # Windows without the right to link: the Hub library copies too
    return root


class TestCacheConformance(Golden, SourceConformance):
    @pytest.fixture(autouse=True)
    def _sample(self, cache):
        self.where = str(cache)

    def make_source(self, ctx):
        return HuggingFaceSource(ctx)

    def location(self):
        return self.where


def test_the_cache_folder(cache, tmp_path):
    found = HuggingFaceSource()
    seen = found.inspect(str(cache), Scope())
    assert seen.revisions == 1 and seen.refs == ("heads/main",) and seen.files == 2
    assert found.detect(str(cache)).platform == "huggingface"
    with pytest.raises(NotFound, match="not in the cache"):
        found.open(FileItem("x", 1, key=f"{C2}/../../../x"))


LIVE = "hf://hf-internal-testing/tiny-random-bert"


def test_the_real_hub():
    try:
        requests.get("https://huggingface.co/api/models/hf-internal-testing/tiny-random-bert", timeout=10).raise_for_status()
    except requests.RequestException:
        pytest.skip("huggingface.co cannot be reached")
    found = HuggingFaceSource()
    seen = found.inspect(LIVE, Scope())
    assert seen.revisions >= 2 and "heads/main" in seen.refs
    head = list(found.revisions(Scope()))[-1]
    config = next(i for i in found.files(head.id) if i.path == "config.json")
    with found.open(config) as data:
        content = data.read()
    assert blob_id(content) == config.hashes["git-blob"] and json.loads(content)["model_type"] == "bert"
    small = min((i for i in found.files(head.id) if "sha256" in i.hashes), key=lambda i: i.size)
    with found.open(small) as data:
        assert hashlib.sha256(data.read()).hexdigest() == small.hashes["sha256"]
