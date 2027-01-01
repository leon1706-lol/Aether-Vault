"""The bucket and HTTP source. Stand-ins are used when their address is given: AV_TEST_S3 (VersityGW with
`--versioning-dir`), AV_TEST_AZURITE, AV_TEST_GCS (fake-gcs-server); the HTTP listing is served here."""
import datetime
import functools
import os
import threading
import uuid
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from av_integrations import remotes_io
from av_integrations import adapters
from av_integrations.adapters.storage import StorageSource, _checked, _Ranged
from av_plugin_sdk.context import Connection, Context
from av_plugin_sdk.errors import AuthError, Damaged, NotFound, PluginError, Unsupported
from av_plugin_sdk.testing import SourceConformance
from av_plugin_sdk.types import Scope
from golden_case import Golden

BIG = os.urandom(300_000)
WHEN = datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc)


def context(options=None, secret="", **settings):
    return Context(connection=Connection("c", "storage", "", secret, {"allow_private": "true", **(options or {})}),
                   settings=settings)


class Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


@pytest.fixture(scope="module")
def web(tmp_path_factory):
    root = tmp_path_factory.mktemp("web")
    (root / "sub").mkdir()
    (root / "a.bin").write_bytes(BIG)
    (root / "sub" / "b.txt").write_bytes(b"text")
    server = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(root)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}/"
    server.shutdown()
    server.server_close()


class TestHttpConformance(Golden, SourceConformance):
    @pytest.fixture(autouse=True)
    def _sample(self, web):
        self.url = web

    def make_source(self, ctx):
        return StorageSource(context())

    def location(self):
        return self.url


def s3_bucket():
    endpoint = os.environ.get("AV_TEST_S3")
    if not endpoint:
        pytest.skip("AV_TEST_S3 is not set")
    boto3 = pytest.importorskip("boto3")
    options = {"AWS_ACCESS_KEY_ID": "avtest", "AWS_ENDPOINT_URL_S3": endpoint, "AWS_REGION": "us-east-1"}
    client = boto3.client("s3", endpoint_url=endpoint, region_name="us-east-1", aws_access_key_id="avtest",
                          aws_secret_access_key="avtestsecret")
    name = f"av-{uuid.uuid4().hex[:12]}"
    client.create_bucket(Bucket=name)
    client.put_bucket_versioning(Bucket=name, VersioningConfiguration={"Status": "Enabled"})

    def put(path, data):
        client.put_object(Bucket=name, Key=f"data/{path}", Body=data)

    def delete(path):
        client.delete_object(Bucket=name, Key=f"data/{path}")

    return f"s3://{name}/data", options, "avtestsecret", put, delete


def gcs_bucket():
    endpoint = os.environ.get("AV_TEST_GCS")
    if not endpoint:
        pytest.skip("AV_TEST_GCS is not set")
    import requests

    name = f"av-{uuid.uuid4().hex[:12]}"
    requests.post(f"{endpoint}/storage/v1/b", json={"name": name, "versioning": {"enabled": True}}, timeout=30).raise_for_status()

    def put(path, data):
        requests.post(f"{endpoint}/upload/storage/v1/b/{name}/o", params={"uploadType": "media", "name": f"data/{path}"},
                      data=data, timeout=30).raise_for_status()

    def delete(path):
        requests.delete(f"{endpoint}/storage/v1/b/{name}/o/data%2F{path}", timeout=30).raise_for_status()

    return f"gs://{name}/data", {"STORAGE_EMULATOR_HOST": endpoint}, "", put, delete


def azure_container():
    connection = os.environ.get("AV_TEST_AZURITE")
    if not connection:
        pytest.skip("AV_TEST_AZURITE is not set")
    blob = pytest.importorskip("azure.storage.blob")
    name = f"av-{uuid.uuid4().hex[:12]}"
    client = blob.BlobServiceClient.from_connection_string(connection).create_container(name)

    def put(path, data):
        client.upload_blob(f"data/{path}", data, overwrite=True)

    return f"az://{name}/data", {}, connection, put, lambda path: client.delete_blob(f"data/{path}")


def read(source, item, offset=0):
    with source.open(item, offset) as data:
        return data.read()


@pytest.mark.parametrize("make", [s3_bucket, gcs_bucket, azure_container])
def test_a_bucket_as_one_revision(make):
    url, options, secret, put, _ = make()
    put("a.bin", BIG)
    put("sub/b.txt", b"text")
    source = StorageSource(context(options, secret))
    seen = source.inspect(url, Scope())
    assert seen.files == 2 and seen.bytes == len(BIG) + 4 and seen.revisions == 1
    [revision] = source.revisions(Scope())
    files = {item.path: item for item in source.files(revision.id)}
    assert read(source, files["a.bin"]) == BIG and read(source, files["sub/b.txt"], 2) == b"xt"
    assert list(source.revisions(Scope(), after=revision.id)) == []


@pytest.mark.parametrize("make", [s3_bucket, gcs_bucket])
def test_object_versions_become_history(make):
    url, options, secret, put, delete = make()
    put("a", b"first")
    put("a", b"second")
    put("b", b"bee")
    delete("b")
    source = StorageSource(context(options, secret, versions=True))
    seen = source.inspect(url, Scope())
    assert seen.revisions == 4 and seen.files == 1
    revisions = list(source.revisions(Scope()))
    assert [r.message for r in revisions] == ["Write a", "Write a", "Write b", "Delete b"]
    assert revisions[1].parents == (revisions[0].id,) and revisions[-1].refs == ("heads/main",)
    states = [{i.path: read(source, i) for i in source.files(r.id)} for r in revisions]
    assert states == [{"a": b"first"}, {"a": b"second"}, {"a": b"second", "b": b"bee"}, {"a": b"second"}]
    assert [r.id for r in source.revisions(Scope(), after=revisions[1].id)] == [r.id for r in revisions[2:]]
    assert len(list(source.revisions(Scope(history=False)))) == 1


@pytest.mark.parametrize("make", [s3_bucket, gcs_bucket])
def test_the_version_list_comes_in_pages(make, monkeypatch):
    url, options, secret, put, _ = make()
    for n in range(5):
        put(f"a{n}", bytes([n]))  # one version each: fake-gcs-server cannot page through the versions of one name
    monkeypatch.setattr(remotes_io, "PAGE", 2)
    env = {**options, **({"AWS_SECRET_ACCESS_KEY": secret} if secret else {})}
    store = remotes_io.open_source(url, True, env)
    changes = list(store.history())
    assert len(changes) == 5 and store.read_version("a0", changes[0].version, 0, 0) == b""


def test_what_is_refused(web, tmp_path):
    source = StorageSource()
    assert source.detect("C:/x") is None and source.detect("ftp://x/y") is None and source.detect("s3://") is None
    assert adapters.create("storage").detect("https://example.invalid/d/").confidence == "likely"
    with pytest.raises(NotFound):
        source.inspect("nothing", Scope())
    with pytest.raises(NotFound, match="no storage address"):
        list(source.files("snapshot-x"))
    with pytest.raises(Unsupported, match="internal address"):
        StorageSource().inspect(web, Scope())
    with pytest.raises(Unsupported, match="keeps no earlier versions"):
        StorageSource(context(versions=True)).inspect(web, Scope())
    with pytest.raises(remotes_io.SourceError, match="keeps no earlier versions"):
        remotes_io.open_source(str(tmp_path)).read_version("a", "1", 0, 1)


def test_reader_errors_and_short_answers():
    for reason, kind in (("not_found", NotFound), ("denied", AuthError), ("changed", Damaged), ("invalid", Unsupported),
                         ("unavailable", PluginError)):
        def fail(reason=reason):
            raise remotes_io.SourceError(reason, "why")

        with pytest.raises(kind):
            _checked(fail)
    with pytest.raises(Damaged, match="another amount"):
        _Ranged(lambda start, length: b"", 4, 0).readinto(bytearray(4))
    assert _Ranged(lambda start, length: b"x", 0, 0).readinto(bytearray(4)) == 0


def test_a_service_that_repeats_a_page_is_refused():
    gcs = object.__new__(remotes_io.GcsSource)
    gcs.prefix, gcs.bucket, gcs.url = "", "b", "gs://b/"
    gcs._ask = lambda *a, **k: SimpleNamespace(json=lambda: {"items": [{"name": "a/.."}], "nextPageToken": "same"})
    s3 = object.__new__(remotes_io.S3Source)
    s3.prefix, s3.bucket = "", "b"
    s3._call = lambda *a, **k: {"IsTruncated": True, "NextKeyMarker": "k"}
    for store in (gcs, s3):
        with pytest.raises(remotes_io.SourceError, match="never ends"):
            list(store.history())


def test_an_empty_listing_and_a_secret_for_http(tmp_path, monkeypatch):
    opened = {}

    class Empty(remotes_io.Source):
        def entries(self):
            return iter(())

    monkeypatch.setattr(remotes_io, "open_source", lambda url, private, env: opened.update(env=env) or Empty())
    source = StorageSource(context({"AWS_REGION": "x", "other": "ignored"}, "Bearer t"))
    seen = source.inspect("https://example.invalid/d/", Scope())
    assert seen.revisions == 0 and list(source.revisions(Scope())) == []
    assert opened["env"]["AV_SOURCE_AUTHORIZATION"] == "Bearer t" and opened["env"]["AWS_REGION"] == "x"
    assert "other" not in opened["env"]


def blob(name, version, current, size=1, minutes=0):
    return SimpleNamespace(name=name, version_id=version, is_current_version=current, size=size,
                           last_modified=WHEN + datetime.timedelta(minutes=minutes))


def test_azure_versions_from_what_the_service_answers():
    # the local Azure emulator keeps no versions, so the service's answers are given here
    store = object.__new__(remotes_io.AzureSource)
    store.prefix, store.url = "p/", "az://c/p/"
    listed = [blob("p/kept", "v1", None), blob("p/kept", "v2", True, minutes=1), blob("p/gone", "v1", None),
              blob("p/..", "v1", True), blob("p/unversioned", None, True)]

    class Container:
        def list_blobs(self, **kwargs):
            assert kwargs["include"] == ["versions"]
            return SimpleNamespace(by_page=lambda: iter([listed]))

        def get_blob_client(self, name):
            return SimpleNamespace(download_blob=lambda **kw: SimpleNamespace(readall=lambda: f"{name}@{kw['version_id']}".encode()))

    store.container = Container()
    changes = list(store.history())
    assert [(c.path, c.version, c.deleted) for c in changes] == [
        ("kept", "v1", False), ("kept", "v2", False), ("gone", "v1", False), ("gone", "", True)]
    assert store.read_version("kept", "v2", 0, 99) == b"p/kept@v2" and store.read_version("kept", "v2", 0, 0) == b""


def test_metadata_and_tags_travel_with_the_objects(web):
    source = StorageSource(context())
    source.inspect(web, Scope())
    revision, = source.revisions(Scope())
    assert revision.extra["objects"]["a.bin"]["content_type"] == "application/octet-stream"
    off = StorageSource(context(object_details=False))
    off.inspect(web, Scope())
    assert next(off.revisions(Scope())).extra == {}

    class Refuses(remotes_io.Source):
        def details(self, path, version=""):
            raise remotes_io.SourceError("denied", "no")

    source.store = Refuses()
    assert source._details("a.bin") == {} and remotes_io.Source().details("x") == {}


class Refused(Exception):
    pass


def test_what_each_service_says_about_an_object(monkeypatch):
    s3 = object.__new__(remotes_io.S3Source)
    s3.bucket, s3.prefix, asked = "b", "p/", []

    def call(name, **which):
        asked.append((name, which))
        if name == "head_object":
            return {"ETag": '"e1"', "ContentType": "text/csv", "Metadata": {"owner": "ann"}}
        if which.get("VersionId"):
            raise remotes_io.SourceError("denied", "no tags")
        return {"TagSet": [{"Key": "stage", "Value": "raw"}]}

    s3._call = call
    assert s3.details("a") == {"etag": "e1", "content_type": "text/csv", "metadata": {"owner": "ann"}, "tags": {"stage": "raw"}}
    assert "tags" not in s3.details("a", "v1") and asked[-1][1] == {"Bucket": "b", "Key": "p/a", "VersionId": "v1"}

    class Blob:
        def get_blob_properties(self, **which):
            return SimpleNamespace(etag='"e2"', metadata={}, content_settings=SimpleNamespace(content_type="a/b"))

        def get_blob_tags(self, **which):
            if which:
                raise Refused()
            return {"k": "v"}

    azure = object.__new__(remotes_io.AzureSource)
    azure.prefix, azure.container = "", SimpleNamespace(get_blob_client=lambda name: Blob())

    def run(what, action):
        try:
            return action()
        except Refused:
            raise remotes_io.SourceError("denied", "no") from None

    azure._call = run
    assert azure.details("a") == {"etag": "e2", "content_type": "a/b", "tags": {"k": "v"}}
    assert "tags" not in azure.details("a", "v1")

    gcs = object.__new__(remotes_io.GcsSource)
    gcs.bucket, gcs.prefix = "b", ""
    gcs._ask = lambda method, path, **kwargs: SimpleNamespace(
        json=lambda: {"etag": "e3", "contentType": "x/y", "metadata": {"m": "1"}, "seen": kwargs["params"]})
    assert gcs.details("a", "7") == {"etag": "e3", "content_type": "x/y", "metadata": {"m": "1"}} == gcs.details("a")


def test_each_version_brings_its_own_details():
    class Versioned(remotes_io.Source):
        def history(self):
            yield remotes_io.Change("a", "v1", 1, 1.0)
            yield remotes_io.Change("a", "v2", 2, 2.0)
            yield remotes_io.Change("a", "", 0, 3.0, True)

        def details(self, path, version=""):
            return {"metadata": {"version": version}}

    source = StorageSource(context(versions=True))
    source.store = Versioned()
    first, second, gone = source.revisions(Scope())
    assert first.extra == {"objects": {"a": {"metadata": {"version": "v1"}}}}
    assert second.extra["objects"]["a"]["metadata"] == {"version": "v2"}
    assert gone.extra == {} and gone.refs == ("heads/main",) and gone.parents == (second.id,)


@pytest.mark.parametrize("bucket", [s3_bucket, gcs_bucket, azure_container])
def test_a_real_service_gives_the_metadata(bucket):
    url, options, secret, put, _delete = bucket()
    put("a.csv", b"1,2")
    source = StorageSource(context(options, secret))
    source.inspect(url, Scope())
    revision, = source.revisions(Scope())
    assert revision.extra["objects"]["a.csv"]["etag"]  # the emulators set no type unless one is uploaded
    versioned = StorageSource(context(options, secret, versions=True))
    versioned.inspect(url, Scope())
    if bucket is not azure_container:  # Azurite keeps no versions
        assert next(versioned.revisions(Scope())).extra["objects"]["a.csv"]["etag"]
