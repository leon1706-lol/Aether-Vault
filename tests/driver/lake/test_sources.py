"""One conformance suite for every writable source, against stand-ins when their address is given:
AV_TEST_S3 (VersityGW or any S3 server, keys AV_TEST_S3_KEY/SECRET), AV_TEST_AZURITE (connection string), AV_TEST_GCS
(fake-gcs-server). The folder source always runs."""
from __future__ import annotations

import os
import uuid

import pytest

from av_integrations import remotes_io as lake


def _folder(tmp_path):
    root = tmp_path / "folder"
    root.mkdir()
    return str(root), {}


def _s3(tmp_path):
    endpoint = os.environ.get("AV_TEST_S3")
    if not endpoint:
        pytest.skip("AV_TEST_S3 is not set")
    boto3 = pytest.importorskip("boto3")
    env = {"AWS_ACCESS_KEY_ID": os.environ.get("AV_TEST_S3_KEY", "avtest"),
           "AWS_SECRET_ACCESS_KEY": os.environ.get("AV_TEST_S3_SECRET", "avtestsecret"),
           "AWS_ENDPOINT_URL_S3": endpoint, "AWS_REGION": "us-east-1"}
    bucket = f"av-{uuid.uuid4().hex[:12]}"
    boto3.client("s3", endpoint_url=endpoint, region_name="us-east-1", aws_access_key_id=env["AWS_ACCESS_KEY_ID"],
                 aws_secret_access_key=env["AWS_SECRET_ACCESS_KEY"]).create_bucket(Bucket=bucket)
    return f"s3://{bucket}/data", env


def _azure(tmp_path):
    connection = os.environ.get("AV_TEST_AZURITE")
    if not connection:
        pytest.skip("AV_TEST_AZURITE is not set")
    blob = pytest.importorskip("azure.storage.blob")
    name = f"av-{uuid.uuid4().hex[:12]}"
    blob.BlobServiceClient.from_connection_string(connection).create_container(name)
    return f"az://{name}/data", {"AZURE_STORAGE_CONNECTION_STRING": connection}


def _gcs(tmp_path):
    endpoint = os.environ.get("AV_TEST_GCS")
    if not endpoint:
        pytest.skip("AV_TEST_GCS is not set")
    import requests

    bucket = f"av-{uuid.uuid4().hex[:12]}"
    requests.post(f"{endpoint}/storage/v1/b", json={"name": bucket}, timeout=30).raise_for_status()
    return f"gs://{bucket}/data", {"STORAGE_EMULATOR_HOST": endpoint}


KINDS = {"folder": _folder, "s3": _s3, "azure": _azure, "gcs": _gcs}


@pytest.fixture(params=sorted(KINDS))
def source(request, tmp_path):
    url, env = KINDS[request.param](tmp_path)
    return lake.open_source(url, allow_private=True, env=env)


def _file(tmp_path, data: bytes):
    path = tmp_path / uuid.uuid4().hex
    path.write_bytes(data)
    return path


def reason(call) -> str:
    with pytest.raises(lake.SourceError) as caught:
        call()
    return caught.value.reason


def test_put_list_read_ranges_and_conditions(source, tmp_path):
    first = source.put("dir/a b+ü.bin", _file(tmp_path, b"0123456789"), None)
    source.put("empty", _file(tmp_path, b""), None)
    listed = {e.path: e for e in source.entries()}
    assert sorted(listed) == ["dir/a b+ü.bin", "empty"]
    entry = listed["dir/a b+ü.bin"]
    assert entry.size == 10 and entry.version == first and listed["empty"].size == 0
    assert source.read(entry.path, entry.version, 3, 4) == b"3456"
    assert source.read(entry.path, entry.version, 0, 100) == b"0123456789"
    assert source.stat(entry.path).version == first and source.stat("missing") is None

    # a second writer who saw nothing is refused; one who saw the version replaces it
    assert reason(lambda: source.put(entry.path, _file(tmp_path, b"new"), None)) == "conflict"
    second = source.put(entry.path, _file(tmp_path, b"second version"), first)
    assert second != first
    assert reason(lambda: source.put(entry.path, _file(tmp_path, b"late"), first)) == "conflict"
    assert reason(lambda: source.read(entry.path, first, 0, 4)) == "changed"
    assert source.read(entry.path, second, 0, 6) == b"second"
    assert reason(lambda: source.delete(entry.path, first)) == "conflict"
    source.delete(entry.path, second)
    assert source.stat(entry.path) is None
    source.delete(entry.path, second)


def test_listing_pages(source, tmp_path, monkeypatch):
    monkeypatch.setattr(lake, "PAGE", 3)
    for n in range(8):
        source.put(f"f{n}", _file(tmp_path, bytes([n])), None)
    assert sorted(e.path for e in source.entries()) == [f"f{n}" for n in range(8)]


def test_a_large_file_goes_up_in_parts(source, tmp_path, monkeypatch):
    monkeypatch.setattr(lake, "MULTIPART", 6 * 1024 * 1024)
    data = os.urandom(13 * 1024 * 1024)
    version = source.put("big", _file(tmp_path, data), None)
    assert source.stat("big").size == len(data)
    assert source.read("big", version, 12 * 1024 * 1024, 1024) == data[12 * 1024 * 1024:][:1024]
