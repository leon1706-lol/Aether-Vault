"""What the data-folder sources say when something is wrong: refusals, changed objects, unreachable services."""
from __future__ import annotations

import datetime
import functools
import socket
import sys
from types import SimpleNamespace

import pytest

from av_cli import remotes_io as lake

WHEN = datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc)


def reason(call) -> str:
    with pytest.raises(lake.SourceError) as caught:
        call()
    return caught.value.reason


def raising(error):
    def call(*_args, **_kwargs):
        raise error

    return call


def test_addresses_that_are_refused(monkeypatch, tmp_path):
    assert reason(lambda: lake.check_endpoint("ftp://example.com", True, False)) == "invalid"
    assert reason(lambda: lake.check_endpoint("https://user:pw@example.com", True, False)) == "invalid"
    assert reason(lambda: lake.check_endpoint("http://127.0.0.1/", False, False)) == "private_address"
    monkeypatch.setattr(lake.socket, "getaddrinfo", raising(socket.gaierror("no such host")))
    assert reason(lambda: lake.check_endpoint("https://nowhere.invalid", True, False)) == "unavailable"
    monkeypatch.undo()
    monkeypatch.setattr(lake.socket, "getaddrinfo", lambda *a, **k: [(0, 0, 0, "", ("93.184.216.34", 80))])
    assert reason(lambda: lake.check_endpoint("http://example.com", False, True)) == "invalid"
    assert reason(lambda: lake.open_source("ftp://somewhere/x")) == "invalid"
    assert reason(lambda: lake.open_source("s3:///only-a-prefix")) == "invalid"
    assert reason(lambda: lake.open_source(str(tmp_path / "missing"))) == "not_found"


def test_a_folder_refuses_links_and_names_outside(tmp_path):
    (tmp_path / "a").write_bytes(b"abc")
    source = lake.open_source(str(tmp_path))
    assert reason(lambda: source.stat("../x")) == "invalid"
    assert source.stat("gone") is None


@pytest.mark.parametrize("module,url", [("boto3", "s3://b/p"), ("azure.storage.blob", "az://c/p")])
def test_a_missing_client_library_is_named(monkeypatch, module, url):
    monkeypatch.setitem(sys.modules, module, None)
    with pytest.raises(lake.SourceError, match="pip install"):
        lake.open_source(url, env={})


def s3_source(**methods):
    pytest.importorskip("boto3")
    source = lake.open_source("s3://bucket/data", env={"AWS_ACCESS_KEY_ID": "k", "AWS_SECRET_ACCESS_KEY": "s",
                                                        "AWS_REGION": "us-east-1"})
    source.client = SimpleNamespace(**methods)
    return source


def client_error(code: str, status: int):
    from botocore.exceptions import ClientError

    return ClientError({"Error": {"Code": code}, "ResponseMetadata": {"HTTPStatusCode": status}}, "op")


@pytest.mark.parametrize("code,status,expected", [("PreconditionFailed", 412, "changed"), ("NoSuchKey", 404, "not_found"),
                                                  ("AccessDenied", 403, "denied"), ("SlowDown", 503, "unavailable")])
def test_bucket_answers_become_reasons(code, status, expected):
    pytest.importorskip("boto3")
    source = s3_source(list_objects_v2=raising(client_error(code, status)))
    assert reason(lambda: list(source.entries())) == expected


def test_bucket_failures_and_conditions(tmp_path):
    pytest.importorskip("boto3")
    assert reason(lambda: list(s3_source(list_objects_v2=raising(OSError("down"))).entries())) == "unavailable"
    pages = iter([{"Contents": [{"Key": "data/a", "Size": 1, "ETag": "e", "LastModified": WHEN},
                                {"Key": "data/../bad", "Size": 1, "ETag": "e", "LastModified": WHEN}],
                   "IsTruncated": True, "NextContinuationToken": "t"}, {}])
    assert [e.path for e in s3_source(list_objects_v2=lambda **k: next(pages)).entries()] == ["a"]
    denied = s3_source(head_object=raising(client_error("AccessDenied", 403)))
    assert reason(lambda: denied.stat("a")) == "denied" and reason(lambda: denied.delete("a", "e")) == "denied"
    absent = s3_source(head_object=raising(client_error("404", 404)))
    assert absent.stat("a") is None and absent.delete("a", "e") is None
    assert reason(lambda: s3_source(head_object=lambda **k: {"ETag": "new"}).delete("a", "old")) == "conflict"
    assert s3_source().read("a", "e", 0, 0) == b""
    local = tmp_path / "f"
    local.write_bytes(b"x")
    assert reason(lambda: s3_source(put_object=raising(client_error("PreconditionFailed", 412))).put("a", local, "e")) == "conflict"
    assert reason(lambda: s3_source(put_object=raising(client_error("AccessDenied", 403))).put("a", local, None)) == "denied"


def test_a_failed_upload_in_parts_is_aborted(tmp_path, monkeypatch):
    pytest.importorskip("boto3")
    monkeypatch.setattr(lake, "MULTIPART", 2)
    local = tmp_path / "big"
    local.write_bytes(b"abcdef")
    aborted = []
    source = s3_source(create_multipart_upload=lambda **k: {"UploadId": "u"}, upload_part=raising(OSError("cut")),
                       abort_multipart_upload=lambda **k: aborted.append(k["UploadId"]))
    assert reason(lambda: source.put("a", local, None)) == "unavailable" and aborted == ["u"]


AZURITE = ("DefaultEndpointsProtocol=http;AccountName=a;AccountKey=a2V5;BlobEndpoint=http://127.0.0.1:1/a;")


def azure_source(env=None):
    pytest.importorskip("azure.storage.blob")
    return lake.open_source("az://container/data", allow_private=True, env=env or {"AZURE_STORAGE_CONNECTION_STRING": AZURITE})


def test_azure_settings_that_are_refused():
    pytest.importorskip("azure.storage.blob")
    assert reason(lambda: azure_source({"OTHER": "1"})) == "invalid"
    assert reason(lambda: azure_source({"AZURE_STORAGE_CONNECTION_STRING": "junk"})) == "invalid"
    assert lake.open_source("az://c/p", allow_private=True,
                            env={"AZURE_STORAGE_ACCOUNT_URL": "http://127.0.0.1:1/a"}).url == "az://c/p/"


def test_azure_answers_become_reasons(tmp_path):
    pytest.importorskip("azure.storage.blob")
    from azure.core import exceptions

    source = azure_source()
    for error, expected in ((exceptions.ResourceModifiedError(), "changed"), (exceptions.ResourceNotFoundError(), "not_found"),
                            (exceptions.ClientAuthenticationError(), "denied"), (exceptions.AzureError("x"), "unavailable")):
        failing = raising(error)
        assert reason(functools.partial(source._call, "x", failing)) == expected

    def blobs(**methods):
        source.container = SimpleNamespace(get_blob_client=lambda name: SimpleNamespace(**methods))

    blobs(get_blob_properties=raising(exceptions.ResourceNotFoundError()))
    assert source.stat("a") is None
    blobs(get_blob_properties=raising(exceptions.ClientAuthenticationError()))
    assert reason(lambda: source.stat("a")) == "denied"
    assert source.read("a", "e", 0, 0) == b""
    local = tmp_path / "f"
    local.write_bytes(b"x")
    blobs(upload_blob=raising(exceptions.ResourceExistsError()))
    assert reason(lambda: source.put("a", local, None)) == "conflict"
    blobs(upload_blob=raising(exceptions.ClientAuthenticationError()))
    assert reason(lambda: source.put("a", local, "e")) == "denied"
    found = SimpleNamespace(size=1, etag='"new"', last_modified=WHEN)
    blobs(delete_blob=raising(exceptions.ResourceModifiedError()), get_blob_properties=lambda: found)
    assert reason(lambda: source.delete("a", "old")) == "conflict"
    blobs(delete_blob=raising(exceptions.ResourceModifiedError()),
          get_blob_properties=raising(exceptions.ResourceNotFoundError()))
    assert source.delete("a", "old") is None
    blobs(delete_blob=raising(exceptions.ResourceNotFoundError()))
    assert source.delete("a", "old") is None
    blobs(delete_blob=raising(exceptions.ClientAuthenticationError()))
    assert reason(lambda: source.delete("a", "old")) == "denied"


class Answer:
    def __init__(self, status=200, headers=None, content=b"", data=None):
        self.status_code, self.headers, self.content, self._data = status, headers or {}, content, data

    def json(self):
        return self._data


@pytest.mark.parametrize("status,expected", [(404, "not_found"), (403, "denied"), (412, "changed"), (302, "unavailable"),
                                             (500, "unavailable")])
def test_http_answers_become_reasons(monkeypatch, status, expected):
    import requests

    monkeypatch.setattr(requests, "request", lambda *a, **k: Answer(status))
    assert reason(lambda: lake._http_answer("GET", "http://x")) == expected
    monkeypatch.setattr(requests, "request", raising(requests.ConnectionError()))
    assert reason(lambda: lake._http_answer("GET", "http://x")) == "unavailable"


def web(monkeypatch, url: str, answer):
    monkeypatch.setattr(lake, "check_endpoint", lambda *a: None)
    monkeypatch.setattr(lake, "_http_answer", answer)
    return lake.open_source(url, env={})


def test_an_http_source_checks_what_the_server_says(monkeypatch, tmp_path):
    silent = web(monkeypatch, "http://host/file", lambda *a, **k: Answer())
    assert reason(lambda: silent.stat("file")) == "invalid"
    dated = web(monkeypatch, "http://host/file",
                lambda *a, **k: Answer(headers={"Content-Length": "3", "Last-Modified": "not a date"}))
    assert [e.mtime for e in dated.entries()] == [0.0]
    gone = web(monkeypatch, "http://host/file", raising(lake.SourceError("not_found", "no")))
    assert gone.stat("file") is None
    refused = web(monkeypatch, "http://host/file", raising(lake.SourceError("denied", "no")))
    assert reason(lambda: refused.stat("file")) == "denied"
    changed = web(monkeypatch, "http://host/file",
                  lambda *a, **k: Answer(headers={"ETag": '"two"'}, content=b"abc"))
    assert changed.read("file", '"one"', 0, 0) == b""
    assert reason(lambda: changed.read("file", '"one"', 0, 3)) == "changed"
    assert changed.read("file", '"two"', 1, 1) == b"b"
    assert reason(lambda: changed.put("file", tmp_path, None)) == "read_only"
    assert reason(lambda: changed.delete("file", "v")) == "read_only"


def test_an_http_listing_stops_at_its_limit(monkeypatch):
    monkeypatch.setattr(lake, "MAX_HTTP_ENTRIES", 1)
    listing = b'[{"name": "a"}, {"name": "b"}, {"name": ".."}]'
    source = web(monkeypatch, "http://host/dir/",
                 lambda method, url, **k: Answer(content=listing, headers={"Content-Length": "1"}))
    assert reason(lambda: list(source.entries())) == "invalid"


def test_cloud_storage_answers_become_reasons(monkeypatch, tmp_path):
    monkeypatch.setattr(lake, "check_endpoint", lambda *a: None)
    env = {"STORAGE_EMULATOR_HOST": "127.0.0.1:1"}
    source = lake.open_source("gs://bucket/data", env=env)
    assert source.api == "http://127.0.0.1:1"

    def answers(by_method):
        def call(method, url, **kwargs):
            found = by_method[method]
            if isinstance(found, Exception):
                raise found
            return found

        monkeypatch.setattr(lake, "_http_answer", call)

    pages = iter([Answer(data={"items": [{"name": "data/a", "size": "1", "generation": 1},
                                         {"name": "data/../x", "size": "1", "generation": 1}], "nextPageToken": "n"}),
                  Answer(data={})])
    monkeypatch.setattr(lake, "_http_answer", lambda *a, **k: next(pages))
    assert [(e.path, e.mtime) for e in source.entries()] == [("a", 0.0)]
    denied, gone, stale = (lake.SourceError(r, r) for r in ("denied", "not_found", "changed"))
    answers({"GET": denied})
    assert reason(lambda: source.stat("a")) == "denied"
    answers({"GET": gone})
    assert source.stat("a") is None and source.delete("a", "1") is None
    assert source.read("a", "1", 0, 0) == b""
    answers({"GET": Answer(headers={"x-goog-generation": "2"}, content=b"abc")})
    assert reason(lambda: source.read("a", "1", 0, 3)) == "changed"
    local = tmp_path / "f"
    local.write_bytes(b"")
    answers({"POST": stale})
    assert reason(lambda: source.put("a", local, "1")) == "conflict"
    answers({"POST": denied})
    assert reason(lambda: source.put("a", local, None)) == "denied"
    current = Answer(data={"size": "1", "generation": 1})
    answers({"GET": current})
    assert reason(lambda: source.delete("a", "2")) == "conflict"
    for error, expected in ((stale, "conflict"), (denied, "denied")):
        answers({"GET": current, "DELETE": error})
        assert reason(lambda: source.delete("a", "1")) == expected
    answers({"GET": current, "DELETE": gone})
    assert source.delete("a", "1") is None


def test_a_cloud_token_is_optional(monkeypatch):
    monkeypatch.setitem(sys.modules, "google.auth", None)
    assert lake.GcsSource._default_token() is None
    requests_module = SimpleNamespace(Request=object)
    credentials = SimpleNamespace(refresh=lambda request: None, token="t")
    auth = SimpleNamespace(default=lambda scopes: (credentials, None), transport=SimpleNamespace(requests=requests_module))
    for name, module in (("google", SimpleNamespace(auth=auth)), ("google.auth", auth),
                         ("google.auth.transport", auth.transport), ("google.auth.transport.requests", requests_module)):
        monkeypatch.setitem(sys.modules, name, module)
    assert lake.GcsSource._default_token() == "t"
    auth.default = raising(RuntimeError("no credentials"))
    assert lake.GcsSource._default_token() is None


def test_folder_links_and_files_that_change_under_a_read(tmp_path, monkeypatch):
    (tmp_path / "folder").mkdir()
    (tmp_path / "folder" / "a").write_bytes(b"abc")
    (tmp_path / "folder" / "a dir").mkdir()
    source = lake.open_source(str(tmp_path / "folder"))
    version = source.stat("a").version
    seen = iter([version, "other"])
    monkeypatch.setattr(source, "_current", lambda target: next(seen))
    assert reason(lambda: source.read("a", version, 0, 2)) == "changed"
    monkeypatch.undo()
    monkeypatch.setattr(type(tmp_path), "is_symlink", lambda self: True)
    assert reason(lambda: source.read("a", version, 0, 2)) == "denied"


def test_listings_skip_what_is_no_entry(monkeypatch):
    page = b'<a name="top">x</a><a href="//[">bad</a><a href="ok">ok</a>'
    source = web(monkeypatch, "http://host/dir/", lambda method, url, **k: Answer(content=page, headers={"Content-Length": "1"}))
    assert [e.path for e in source.entries()] == ["ok"]
    listing = b'[{"name": ".."}]'
    odd = web(monkeypatch, "http://host/dir/", lambda *a, **k: Answer(content=listing))
    assert list(odd.entries()) == []
    assert len(lake.fingerprint("s3://bucket/x")) == 16


def test_a_broken_listing_page_is_refused(monkeypatch):
    class Answer:
        content = b"<![\x00"

    def feed(_parser, _text):  # what html.parser does with this page before Python 3.13
        raise AssertionError("expected name token")

    monkeypatch.setattr(lake._Links, "feed", feed)
    with pytest.raises(lake.SourceError) as caught:
        lake.HttpSource._listed(Answer(), "http://host/dir/")
    assert caught.value.reason == "invalid"
