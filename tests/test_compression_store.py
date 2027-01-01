"""Large objects are stored compressed locally; restore, verify, upload and gc see the same raw bytes."""
import hashlib
import json
import os
import random
from pathlib import Path

import pytest
from click.testing import CliRunner

from av_core import codec as objcodec
from python.av_engine import objstore
from python.av_cli.main import cli


def weights(n: int) -> bytes:
    rng = random.Random(7)
    return b"".join(bytes((rng.choice((0x3C, 0x3D, 0xBC, 0xBD)), rng.randrange(256))) for _ in range(n // 2))


def av(*args, code=0):
    result = CliRunner().invoke(cli, ["--output", "json", *args])
    assert result.exit_code == code, result.output
    return json.loads(result.output.strip().splitlines()[-1])


def commit(repo, name, data, message="m"):
    (repo / name).write_bytes(data)
    av("add", name)
    return av("commit", "-m", message, "--no-upload")["data"]["hash"]


def stored(repo, data):
    return objstore.object_file(repo, hashlib.sha256(data).hexdigest())


@pytest.fixture
def repo(repo):
    """These tests are about compressed stores, so the repository opts in."""
    config = repo / ".av" / "config"
    config.write_text(json.dumps({**json.loads(config.read_text(encoding="utf-8")), "compress": "on"}), encoding="utf-8")
    return repo


@pytest.fixture
def big():
    return weights(3 * 1024 * 1024)


def test_commit_stores_a_large_object_compressed_and_checkout_restores_it_byte_for_byte(repo, big):
    commit(repo, "w.bin", big)
    path = stored(repo, big)
    assert objcodec.is_encoded(path) and path.stat().st_size < len(big) * 0.9
    assert objstore.hash_object(path) == hashlib.sha256(big).hexdigest() and objstore.raw_size(path) == len(big)
    (repo / "w.bin").unlink()
    av("restore", "--source", "HEAD", "w.bin")
    assert (repo / "w.bin").read_bytes() == big


def test_incompressible_and_small_objects_stay_raw(repo):
    noise = os.urandom(2 * 1024 * 1024)
    commit(repo, "noise.bin", noise)
    commit(repo, "small.txt", b"tiny " * 100, "s")
    assert not objcodec.is_encoded(stored(repo, noise)) and stored(repo, noise).read_bytes() == noise


def test_compression_can_be_switched_off(repo, big, monkeypatch):
    monkeypatch.setenv("AV_COMPRESS", "0")
    commit(repo, "w.bin", big)
    assert not objcodec.is_encoded(stored(repo, big))
    monkeypatch.delenv("AV_COMPRESS")
    cfg = repo / ".av" / "config"
    data = json.loads(cfg.read_text(encoding="utf-8"))
    data["compress"] = "off"
    cfg.write_text(json.dumps(data), encoding="utf-8")
    assert objstore.compression_enabled(repo) is False
    monkeypatch.setenv("AV_COMPRESS", "1")
    assert objstore.compression_enabled(repo) is True


def test_gc_compress_and_decompress_round_trip(repo, big, monkeypatch):
    monkeypatch.setenv("AV_COMPRESS", "0")
    commit(repo, "w.bin", big)
    monkeypatch.delenv("AV_COMPRESS")
    path = stored(repo, big)
    packed = av("gc", "--compress")["data"]
    assert packed["local"] and packed["converted"] == 1 and packed["bytes_after"] < packed["bytes_before"]
    assert objcodec.is_encoded(path)
    unpacked = av("gc", "--decompress")["data"]
    assert unpacked["converted"] == 1 and path.read_bytes() == big
    assert av("gc", "--compress", "--decompress", code=15)["ok"] is False


def test_a_raw_object_that_begins_with_the_magic_is_wrapped_and_still_reads_back(repo):
    data = objcodec.MAGIC + b"\x01\x01" + bytes(8) + os.urandom(1000)
    commit(repo, "odd.bin", data)
    path = stored(repo, data)
    assert objcodec.is_encoded(path) and b"".join(objcodec.iter_object(path)) == data
    (repo / "odd.bin").unlink()
    av("restore", "--source", "HEAD", "odd.bin")
    assert (repo / "odd.bin").read_bytes() == data


def test_a_damaged_compressed_object_is_reported_corrupt_not_restored(repo, big):
    commit(repo, "w.bin", big)
    path = stored(repo, big)
    raw = bytearray(path.read_bytes())
    raw[len(raw) // 2] ^= 0xFF
    path.write_bytes(bytes(raw))
    (repo / "w.bin").unlink()
    result = CliRunner().invoke(cli, ["restore", "--source", "HEAD", "w.bin"])
    assert result.exit_code != 0 and not (repo / "w.bin").exists()


def test_compress_object_skips_missing_encoded_and_busy_files(repo, big, monkeypatch):
    assert objstore.compress_object(repo / "nope") == "skipped"
    commit(repo, "w.bin", big)
    path = stored(repo, big)
    assert objstore.compress_object(path) == "skipped"
    assert objstore.decompress_object(path) is True and objstore.decompress_object(path) is False
    monkeypatch.setattr(os, "replace", lambda *a: (_ for _ in ()).throw(PermissionError("in use")))
    assert objstore.compress_object(path) == "skipped" and path.read_bytes() == big
    assert objstore.compress_object(path, force=True) == "skipped"


def test_compress_object_leaves_incompressible_files_even_when_forced_if_larger(repo):
    path = repo / ".av" / "objects" / "aa" / "bb"
    path.parent.mkdir(parents=True)
    path.write_bytes(os.urandom(2 * 1024 * 1024))
    assert objstore.compress_object(path, force=True) == "skipped" and not objcodec.is_encoded(path)


def test_compress_all_ignores_temp_and_foreign_files(repo, big, monkeypatch):
    monkeypatch.setenv("AV_COMPRESS", "0")
    commit(repo, "w.bin", big)
    monkeypatch.delenv("AV_COMPRESS")
    objects = repo / ".av" / "objects"
    (objects / "README").write_text("x", encoding="utf-8")
    (objects / "zz").mkdir()
    (objects / "zz" / "x.tmp.1").write_bytes(b"x")
    assert objstore.compress_all(repo)["converted"] == 1
    assert objstore.compress_all(repo / "none")["converted"] == 0


class FakeRegistry:
    def __init__(self, encodings):
        self.encodings, self.posts = encodings, []

    def head(self, url, timeout=None):
        return type("R", (), {"status_code": 404, "headers": {}})()

    def post(self, url, data=None, headers=None, timeout=None):
        body = data.read() if hasattr(data, "read") else b"".join(data)
        self.posts.append((headers or {}, body))
        return type("R", (), {"status_code": 201, "headers": {}})()

    def get(self, url, timeout=None):
        return type("R", (), {"status_code": 200, "json": lambda s: {"object_encodings": self.encodings}})()


@pytest.mark.parametrize("encodings, sent_compressed", [(["avz1"], True), ([], False)])
def test_upload_sends_the_compressed_bytes_only_to_a_registry_that_accepts_them(repo, big, encodings, sent_compressed):
    from python.av_engine.client import VaultClient

    commit(repo, "w.bin", big)
    path = stored(repo, big)
    client = VaultClient("http://registry.test", None)
    client.session = FakeRegistry(encodings)
    assert client.upload_object(path, hashlib.sha256(big).hexdigest()) is True
    headers, body = client.session.posts[0]
    if sent_compressed:
        assert headers == {"X-AV-Object-Encoding": "avz1"} and body == path.read_bytes()
    else:
        assert headers == {} and body == big


def test_download_helper_compresses_after_a_verified_fetch(repo, big):
    from python.av_engine import sync

    digest = hashlib.sha256(big).hexdigest()

    class Remote:
        def download_object(self, h, dest, encoded=False):
            Path(dest).parent.mkdir(parents=True, exist_ok=True)
            Path(dest).write_bytes(big)
            return True

    assert sync._download_and_pack(Remote(), repo, digest) is True
    assert objcodec.is_encoded(objstore.object_file(repo, digest))

    class Failing:
        def download_object(self, h, dest, encoded=False):
            return False

    assert sync._download_and_pack(Failing(), repo, "ab" + "0" * 62) is False


def test_decompress_keeps_a_magic_prefixed_object_behind_its_stored_header(repo):
    data = objcodec.MAGIC + b"\x01\x01" + bytes(8) + os.urandom(1000)
    commit(repo, "odd.bin", data)
    path = stored(repo, data)
    assert objstore.decompress_object(path) is False and objcodec.is_encoded(path)
    assert objstore.compress_object(path) == "skipped"


def test_a_missing_zstandard_leaves_the_object_raw_instead_of_failing_the_commit(repo, big, monkeypatch):
    def boom(sample):
        raise ImportError("no zstandard")

    monkeypatch.setattr(objcodec, "pick_stride", boom)
    commit(repo, "w.bin", big)
    assert stored(repo, big).read_bytes() == big


def test_gc_compress_prints_what_it_did_in_text_mode(repo, big, monkeypatch):
    monkeypatch.setenv("AV_COMPRESS", "0")
    commit(repo, "w.bin", big)
    monkeypatch.setenv("AV_COMPRESS", "1")  # an explicit yes wins over the config
    done = CliRunner().invoke(cli, ["gc", "--compress"])
    assert done.exit_code == 0 and "rewritten" in done.output and "Store size" in done.output
    assert objstore.compression_enabled(repo)


def test_a_damaged_compressed_object_is_reported_not_crashed_on(repo, big):
    from av_cli import core

    commit(repo, "w.bin", big)
    path = stored(repo, big)
    path.write_bytes(path.read_bytes()[:40])
    assert core._object_digest(path) == "damaged"
    with open(repo / "out", "wb") as sink:
        assert core._stream_piece(sink, path, hashlib.sha256()) == "damaged"


def test_compression_is_off_by_default_outside_a_repository(monkeypatch):
    monkeypatch.delenv("AV_COMPRESS", raising=False)
    assert not objstore.compression_enabled()


def test_a_fetched_object_is_left_raw_when_compression_is_off(repo, big, monkeypatch):
    from av_engine import sync

    monkeypatch.setenv("AV_COMPRESS", "0")
    digest = hashlib.sha256(big).hexdigest()

    class Registry:
        def download_object(self, sha, dest, encoded=False):
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(big)
            return True

    assert sync._download_and_pack(Registry(), repo, digest)
    assert objstore.object_file(repo, digest).read_bytes() == big


@pytest.mark.parametrize("switch", ["0", "1"])
def test_a_committed_avz1_blob_is_restored_as_itself_however_it_reached_the_store(repo, big, monkeypatch, switch):
    """A file that is itself a valid avz1 blob, left raw in the store (a download, or compression off)."""
    import io

    out = io.BytesIO()
    objcodec.encode_stream(io.BytesIO(big), len(big), out, 2)
    blob = out.getvalue()
    monkeypatch.setenv("AV_COMPRESS", switch)
    commit(repo, "blob.bin", blob)
    path = stored(repo, blob)
    for raw_in_store in (False, True):
        if raw_in_store:
            path.write_bytes(blob)
        assert b"".join(objstore.iter_object(path)) == blob
        (repo / "blob.bin").unlink()
        assert CliRunner().invoke(cli, ["checkout", "main", "--force"]).exit_code == 0
        assert (repo / "blob.bin").read_bytes() == blob
    assert not objcodec.is_encoded(path) and objcodec.decoded_size(path) is None
