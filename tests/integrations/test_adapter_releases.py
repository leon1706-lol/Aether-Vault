"""GitHub, GitLab, Zenodo and OpenML against a local server answering in the shapes of their APIs; public records live
when AV_TEST_LIVE=1."""
import hashlib
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest

from av_integrations import adapters
from av_integrations.adapters.releases import GitHubSource, GitLabSource, OpenMlSource, ZenodoSource
from av_plugin_sdk.context import Connection, Context
from av_plugin_sdk.errors import Damaged, NotFound
from av_plugin_sdk.testing import SourceConformance
from av_plugin_sdk.types import Scope
from golden_case import Golden

DATA = b"0123456789" * 50
SHA = hashlib.sha256(DATA).hexdigest()
MD5 = hashlib.md5(DATA).hexdigest()


class Server(ThreadingHTTPServer):
    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.server_address[1]}"
        self.routes, self.links, self.seen = {}, {}, []


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_HEAD(self):
        self.do_GET(body=False)

    def do_GET(self, body=True):
        parts = urlsplit(self.path)
        page = parse_qs(parts.query).get("page", ["1"])[0]
        key = parts.path + (f"#{page}" if page != "1" else "")
        self.server.seen.append((parts.path, dict(self.headers)))
        answer = self.server.routes.get(key)
        if answer is None:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        data = answer if isinstance(answer, bytes) else json.dumps(answer).replace("BASE", self.server.base).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        if key in self.server.links:
            self.send_header("Link", f'<{self.server.links[key].replace("BASE", self.server.base)}>; rel="next"')
        self.end_headers()
        if body:
            self.wfile.write(data)


@pytest.fixture
def server():
    server = Server()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


def context(server, **settings):
    return Context(connection=Connection("c", "releases", server.base, "secret", {"allow_private": "true"}),
                   settings=settings)


def asset(number, name="model.bin", **extra):
    return {"id": number, "name": name, "size": len(DATA), "digest": f"sha256:{SHA}", **extra}


def release(number, tag, when, assets, **extra):
    return {"id": number, "tag_name": tag, "name": f"Release {tag}", "body": "notes", "published_at": when,
            "author": {"login": "ann"}, "target_commitish": "main", "assets": assets, **extra}


def github(server):
    base = "/repos/o/r"
    server.routes[f"{base}/releases"] = [release(2, "v2", "2026-02-01T00:00:00Z", [asset(20)]),
                                         release(3, "v3", "2026-03-01T00:00:00Z", [], draft=True)]
    server.routes[f"{base}/releases#2"] = [release(1, "v1", "2026-01-01T00:00:00Z", [asset(10, digest=None)])]
    server.links[f"{base}/releases"] = f"BASE{base}/releases?page=2"
    for number in (10, 20):
        server.routes[f"{base}/releases/assets/{number}"] = DATA
    run = {"id": 5, "head_sha": "abc"}
    server.routes[f"{base}/actions/artifacts"] = {"artifacts": [
        {"id": 7, "name": "dist", "size_in_bytes": len(DATA), "digest": f"sha256:{SHA}", "workflow_run": run,
         "created_at": "2026-04-01T00:00:00Z", "expires_at": "2026-07-01T00:00:00Z"},
        {"id": 8, "name": "dist", "size_in_bytes": len(DATA), "workflow_run": run, "created_at": "2026-04-01T00:00:00Z"},
        {"id": 9, "name": "old", "size_in_bytes": 1, "expired": True}]}
    for number in (7, 8):
        server.routes[f"{base}/actions/artifacts/{number}/zip"] = DATA


def gitlab(server):
    base = "/api/v4/projects/group%2Fproj"
    server.routes[f"{base}/packages"] = [
        {"id": 1, "name": "tool", "version": "1.0", "package_type": "generic", "created_at": "2026-01-01T00:00:00Z"},
        {"id": 2, "name": "lib", "version": "1.0", "package_type": "npm", "created_at": "2026-01-02T00:00:00Z"}]
    entry = {"file_name": "tool.bin", "size": len(DATA), "file_sha256": SHA}
    server.routes[f"{base}/packages/1/package_files"] = [entry, entry]
    server.routes[f"{base}/packages/2/package_files"] = [{"file_name": "a.tgz", "size": 1}]
    server.routes[f"{base}/packages/generic/tool/1.0/tool.bin"] = DATA
    server.routes[f"{base}/jobs"] = [
        {"id": 4, "name": "build", "ref": "main", "commit": {"id": "abc"}, "created_at": "2026-02-01T00:00:00Z",
         "artifacts_file": {"filename": "artifacts.zip", "size": len(DATA)}},
        {"id": 5, "name": "lint", "artifacts_file": None}]
    server.routes[f"{base}/jobs/4/artifacts"] = DATA


def zenodo(server):
    def record(number, when, files):
        return {"id": number, "doi": f"10.5281/zenodo.{number}", "files": files,
                "links": {"versions": "BASE/api/records/2/versions"},
                "metadata": {"title": "Set", "description": "d", "publication_date": when, "version": str(number),
                             "license": {"id": "cc-by-4.0"}}}

    def file(number):
        return {"key": "data.csv", "size": len(DATA), "checksum": f"md5:{MD5}",
                "links": {"self": f"BASE/api/records/{number}/files/data.csv/content"}}

    server.routes["/api/records/2"] = record(2, "2026-02-01", [file(2)])
    server.routes["/api/records/2/versions"] = {"hits": {"hits": [record(2, "2026-02-01", [file(2)])]},
                                                "links": {"next": "BASE/api/records/2/versions?page=2"}}
    server.routes["/api/records/2/versions#2"] = {"hits": {"hits": [record(1, "2026-01-01", [file(1)]),
                                                                    record(3, "2026-03-01", [])]}, "links": {}}
    for number in (1, 2):
        server.routes[f"/api/records/{number}/files/data.csv/content"] = DATA


def openml(server):
    server.routes["/api/v1/json/data/61"] = {"data_set_description": {
        "id": "61", "name": "iris", "version": "1", "format": "ARFF", "description": "flowers", "licence": "Public",
        "upload_date": "2014-04-06T23:19:24", "md5_checksum": MD5, "url": "BASE/data/iris.arff"}}
    server.routes["/data/iris.arff"] = DATA


CASES = {"github": (GitHubSource, github, "https://github.com/o/r", {"artifacts": True}),
         "gitlab": (GitLabSource, gitlab, "https://gitlab.com/group/proj", {"artifacts": True}),
         "zenodo": (ZenodoSource, zenodo, "https://zenodo.org/records/2", {}),
         "openml": (OpenMlSource, openml, "openml://61", {})}


class _Conformance(Golden, SourceConformance):
    platform = ""

    @pytest.fixture(autouse=True)
    def _sample(self, server):
        CASES[self.platform][1](server)
        self.server = server

    def make_source(self, ctx):
        _, _, _, settings = CASES[self.platform]
        return CASES[self.platform][0](context(self.server, **settings))

    def location(self):
        return CASES[self.platform][2]


class TestGitHub(_Conformance):
    platform = "github"


class TestGitLab(_Conformance):
    platform = "gitlab"


class TestZenodo(_Conformance):
    platform = "zenodo"


class TestOpenMl(_Conformance):
    platform = "openml"


def opened(server, platform, scope=Scope(), **settings):
    source_class, fill, location, defaults = CASES[platform]
    fill(server)
    source = source_class(context(server, **{**defaults, **settings}))
    return source, source.inspect(location, scope)


def read_all(source):
    result = {}
    for revision in source.revisions(Scope()):
        for item in source.files(revision.id):
            assert source.open(item).read() == DATA and source.open(item, 7).read() == DATA[7:]
            result[revision.id, item.path] = item
    return result


def test_github_releases_and_artifacts(server):
    source, seen = opened(server, "github")
    assert [r.id for r in source.revisions(Scope())] == ["release-1", "release-2", "run-5"]
    assert seen.refs == ("tags/v1", "tags/v2") and sorted(w.code for w in seen.warnings) == ["draft", "expired"]
    files = read_all(source)
    assert set(files) == {("release-1", "model.bin"), ("release-2", "model.bin"), ("run-5", "dist.zip"),
                          ("run-5", "dist-8.zip")}
    assert files["release-2", "model.bin"].hashes == {"sha256": SHA} and files["release-1", "model.bin"].hashes == {}
    assert any(h.get("Authorization") == "Bearer secret" for _, h in server.seen)
    assert [r.id for r in source.revisions(Scope(history=False))] == ["run-5"]
    assert [r.id for r in source.revisions(Scope(since="2026-02-01"))] == ["release-2", "run-5"]
    assert [r.id for r in source.revisions(Scope(), after="release-2")] == ["run-5"]


def test_github_without_artifacts(server):
    source, seen = opened(server, "github", artifacts=False)
    assert seen.revisions == 2


def test_gitlab_packages_and_job_artifacts(server):
    source, seen = opened(server, "gitlab")
    assert [r.id for r in source.revisions(Scope())] == ["package-1", "job-4"]
    assert [w.code for w in seen.warnings] == ["package-type"] and seen.refs == ("tags/tool-1.0",)
    assert set(read_all(source)) == {("package-1", "tool.bin"), ("job-4", "artifacts.zip")}
    assert all(h.get("PRIVATE-TOKEN") == "secret" for _, h in server.seen)
    assert opened(server, "gitlab", artifacts=False)[1].revisions == 1


def test_zenodo_versions(server):
    source, seen = opened(server, "zenodo")
    assert [r.id for r in source.revisions(Scope())] == ["record-1", "record-2", "record-3"]
    assert [w.code for w in seen.warnings] == ["restricted"]
    files = read_all(source)
    assert files["record-1", "data.csv"].hashes == {"md5": MD5}
    assert next(source.revisions(Scope())).extra["license"] == {"id": "cc-by-4.0"}


def test_openml_dataset(server):
    source, seen = opened(server, "openml")
    assert seen.files == 1 and seen.bytes == len(DATA)
    assert set(read_all(source)) == {("dataset-61", "iris.arff")}


@pytest.mark.parametrize("platform,location,wrong", [
    ("github", "github://o/r", "https://example.com/o/r"), ("gitlab", "gitlab://group/sub/proj", "gitlab://one"),
    ("zenodo", "zenodo://12", "zenodo://x"), ("openml", "https://www.openml.org/d/61", "https://openml.invalid/d/1")])
def test_addresses(platform, location, wrong):
    source = adapters.create(platform)
    assert source.detect(location).platform == platform and source.detect(wrong) is None
    with pytest.raises(NotFound, match="not a"):
        source.inspect(wrong, Scope())
    with pytest.raises(NotFound, match="was opened"):
        list(source.revisions(Scope()))


def test_what_is_refused(server):
    source, _ = opened(server, "github")
    with pytest.raises(NotFound, match="is not there"):
        list(source.files("release-99"))
    server.routes["/repos/o/r/releases"] = [release(2, "v2", "", [asset(1, "../x")])]
    server.links.clear()
    with pytest.raises(Damaged, match="not a usable name"):
        source.inspect("github://o/r", Scope())
    server.routes["/repos/o/r/releases"] = [release(2, "v2", "", []), release(2, "v2", "", [])]
    with pytest.raises(Damaged, match="twice"):
        source.inspect("github://o/r", Scope())
    server.routes["/api/records/2"] = {"id": 2, "links": {"versions": "BASE/api/records/2/versions"}}
    server.routes["/api/records/2/versions"] = {"hits": {"hits": []}, "links": {"next": "BASE/api/records/2/versions"}}
    records = ZenodoSource(context(server))
    with pytest.raises(Damaged, match="never ends"):
        records.inspect("zenodo://2", Scope())


def test_too_many_entries(server, monkeypatch):
    monkeypatch.setattr("av_integrations.adapters.releases._MAX", 1)
    with pytest.raises(Damaged, match="more than"):
        opened(server, "github")


live = pytest.mark.skipif(os.environ.get("AV_TEST_LIVE") != "1", reason="AV_TEST_LIVE is not 1")


@live
@pytest.mark.parametrize("platform,location", [
    ("github", "github://cli/cli"), ("gitlab", "gitlab://gitlab-org/cli"),
    ("zenodo", "zenodo://6615455"), ("openml", "openml://61")])
def test_against_the_real_service(platform, location):
    # GitHub allows 60 anonymous requests an hour per address, which shared CI runners use up: the job's token goes along
    token = os.environ.get("AV_TEST_GITHUB_TOKEN", "") if platform == "github" else ""
    signed = Context(adapter=platform, connection=Connection(platform, platform, secret=token)) if token else None
    source = adapters.create(platform, signed)
    seen = source.inspect(location, Scope(history=False) if platform != "openml" else Scope())
    assert seen.revisions >= 1 and seen.files >= 1 and seen.bytes > 0
    revision = next(source.revisions(Scope(history=False)))
    item = min(source.files(revision.id), key=lambda i: i.size)
    with source.open(item) as data:
        got = data.read(1 << 24)
    if len(got) == item.size:
        for kind, digest in item.hashes.items():
            assert hashlib.new(kind, got).hexdigest() == digest
    else:
        assert len(got) == 1 << 24
