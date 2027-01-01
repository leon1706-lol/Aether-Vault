# ruff: noqa: F811
"""Compression is opt-in: the repo setting, `--compress` on every command that moves objects, and the registry side."""
import hashlib
import io
import json
import os
import random
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_server import client, db, server_module  # noqa: E402,F401,F811

from av_engine import objstore  # noqa: E402
from av_engine.client import VaultClient  # noqa: E402
from av_cli.main import cli  # noqa: E402
from av_engine.sync import _download_and_pack  # noqa: E402
from av_core import codec as objcodec  # noqa: E402
from av_server import backends

PACKED = {"X-AV-Accept-Object-Encoding": "avz1"}


def weights(seed: int, n: int = 2 * 1024 * 1024) -> bytes:
    rng = random.Random(seed)
    return b"".join(bytes((rng.randrange(256), rng.choice((0x3C, 0x3D)))) for _ in range(n // 2))


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def av(*args, code=0):
    result = CliRunner().invoke(cli, ["--output", "json", *args])
    assert result.exit_code == code, result.output
    return json.loads(result.output.strip().splitlines()[-1])["data"]


@pytest.fixture()
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("AV_COMPRESS", raising=False)
    monkeypatch.setenv("AV_REMOTE_URL", "http://127.0.0.1:9")
    av("init", "--mode", "local", "--yes", "--no-repl")
    return tmp_path


def stored_compressed(repo: Path, data: bytes) -> bool:
    return objcodec.is_encoded(objstore.object_file(repo, digest(data)))


def commit(repo: Path, seed: int, *flags: str) -> bool:
    data = weights(seed)
    (repo / f"w{seed}.bin").write_bytes(data)
    av("add", f"w{seed}.bin")
    av("commit", "-m", str(seed), "--no-upload", *flags)
    return stored_compressed(repo, data)


def test_compression_is_off_until_the_repository_asks_for_it(repo):
    assert av("config")["compression"] == "off"
    assert commit(repo, 1) is False
    assert av("config", "--compression", "on")["changed"] == {"compression": "on"}
    assert av("config")["compression"] == "on"
    assert commit(repo, 2) is True
    av("config", "--compression", "off")
    assert commit(repo, 3) is False


def test_the_command_flag_beats_the_repository_and_the_environment(repo, monkeypatch):
    assert commit(repo, 1, "--compress") is True
    assert "AV_COMPRESS" not in os.environ
    av("config", "--compression", "on")
    assert commit(repo, 2, "--no-compress") is False
    monkeypatch.setenv("AV_COMPRESS", "1")
    assert commit(repo, 3, "--no-compress") is False
    assert os.environ["AV_COMPRESS"] == "1"  # the flag only lasts for its command


def test_init_flag_sets_the_new_repository(tmp_path, monkeypatch):
    for flag, expected in (("--compress", "on"), ("--no-compress", "off")):
        target = tmp_path / expected
        target.mkdir()
        monkeypatch.chdir(target)
        av("init", "--mode", "local", "--yes", "--no-repl", flag)
        assert av("config")["compression"] == expected


@pytest.mark.parametrize("command", ["commit", "push", "pull", "fetch", "checkout", "merge", "watch", "clone", "init"])
def test_every_command_that_moves_objects_offers_the_flag(command):
    text = CliRunner().invoke(cli, [command, "--help"]).output
    assert "--compress" in text and "--no-compress" in text


def test_checkout_compresses_what_it_has_to_restore_and_keeps_the_bytes(repo):
    commit(repo, 1)
    av("gc", "--compress")
    (repo / "w1.bin").unlink()
    av("checkout", "main", "--force", "--compress")
    assert (repo / "w1.bin").read_bytes() == weights(1)
    av("gc", "--decompress")
    assert not stored_compressed(repo, weights(1))


# --- the registry ---

def upload(db, data: bytes) -> str:
    assert db.post(f"/api/objects/{digest(data)}", content=data).status_code == 201
    return digest(data)


def on_disk(object_id: str) -> Path:
    return server_module.storage.get_object_path(object_id)


def unpack(body: bytes) -> bytes:
    return b"".join(objcodec.iter_decoded(io.BytesIO(body)))


@pytest.mark.parametrize("at_rest", [False, True])
def test_downloads_are_raw_unless_the_client_asks_for_avz1(db, monkeypatch, at_rest):
    monkeypatch.setenv("AV_SERVER_COMPRESS", "1" if at_rest else "0")
    data = weights(11)
    object_id = upload(db, data)
    assert objcodec.is_encoded(on_disk(object_id)) is at_rest

    plain = db.get(f"/api/objects/{object_id}")
    assert plain.content == data and "x-av-object-encoding" not in plain.headers
    assert plain.headers["content-length"] == str(len(data))
    packed = db.get(f"/api/objects/{object_id}", headers=PACKED)
    assert packed.headers["x-av-object-encoding"] == "avz1" and len(packed.content) < len(data)
    assert unpack(packed.content) == data and packed.headers["etag"] != plain.headers["etag"]
    assert db.head(f"/api/objects/{object_id}").headers["content-length"] == str(len(data))


def test_objects_not_worth_packing_are_sent_raw_even_when_asked(db, monkeypatch):
    monkeypatch.setenv("AV_SERVER_COMPRESS", "0")
    for data in (b"small" * 10, os.urandom(2 * 1024 * 1024)):
        got = db.get(f"/api/objects/{upload(db, data)}", headers=PACKED)
        assert got.content == data and "x-av-object-encoding" not in got.headers


def test_batch_download_and_the_storage_backend_give_raw_bytes_of_a_compressed_object(db, monkeypatch):
    monkeypatch.setenv("AV_SERVER_COMPRESS", "1")
    data = weights(12)
    object_id = upload(db, data)
    frame = db.post("/api/sync/batch-download", json=[object_id]).content
    assert frame == object_id.encode() + len(data).to_bytes(8, "big") + data

    local = backends.LocalBackend(server_module.storage, None)
    assert b"".join(local.open(object_id)) == data
    assert b"".join(local.open(object_id, 1_500_000, 100)) == data[1_500_000:1_500_100]
    assert b"".join(local.open(object_id, len(data) - 5)) == data[-5:]
    assert local.stat(object_id) == len(data) and (object_id, len(data)) in list(local.list())


# --- the client against that registry ---

class Wire(VaultClient):
    """A VaultClient whose requests go to the in-process registry."""

    def __init__(self, db):
        super().__init__("http://testserver")
        self.sent = []

        class Session:
            def post(_, url, data=None, headers=None, **kwargs):
                body = data.read() if hasattr(data, "read") else data
                self.sent.append((headers or {}, len(body)))
                return db.post(url, content=body, headers=headers or {})

            def head(_, url, **kwargs):
                return db.head(url)

        self.session = Session()

    def object_encodings(self):
        return frozenset({"avz1"})


def test_push_packs_a_raw_object_on_the_wire_only_when_asked(db, monkeypatch, tmp_path):
    for seed, asked in ((21, False), (22, True)):
        monkeypatch.setenv("AV_COMPRESS", "1" if asked else "0")
        data = weights(seed)
        source = tmp_path / str(seed)
        source.write_bytes(data)
        wire = Wire(db)
        assert wire.upload_object(source, digest(data), known_missing=True)
        headers, size = wire.sent[0]
        assert (size < len(data)) is asked and (headers.get("X-AV-Object-Encoding") == "avz1") is asked
        assert db.get(f"/api/objects/{digest(data)}").content == data


class Reply:
    def __init__(self, response):
        self.status_code, self.headers, self._body = response.status_code, response.headers, response.content

    def iter_content(self, chunk_size):
        yield self._body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_a_compressing_repository_downloads_and_keeps_the_packed_form(db, monkeypatch, repo):
    data = weights(31)
    object_id = upload(db, data)
    asked = []

    class Session:
        def get(_, url, headers=None, **kwargs):
            asked.append(headers or {})
            return Reply(db.get(url, headers=headers or {}))

    wire = VaultClient("http://testserver")
    wire.session = Session()
    assert _download_and_pack(wire, repo, object_id)
    assert asked[-1] == {} and not stored_compressed(repo, data)
    objstore.object_file(repo, object_id).unlink()
    monkeypatch.setenv("AV_COMPRESS", "1")
    assert _download_and_pack(wire, repo, object_id)
    assert asked[-1] == PACKED and stored_compressed(repo, data)
    assert objstore.hash_object(objstore.object_file(repo, object_id)) == object_id


# --- edges ---

def test_config_says_what_to_run_to_convert_existing_objects(repo):
    for setting, flag in (("on", "--compress"), ("off", "--decompress")):
        out = CliRunner().invoke(cli, ["config", "--compression", setting]).output
        assert f"Turned object compression {setting}" in out and f"av gc {flag}" in out


def test_compressor_and_reader_edges(tmp_path):
    assert objcodec.pick_stride(bytes(64 * 1024)) is not None  # accepted early, no other stride compared
    tiny = tmp_path / "tiny"
    tiny.write_bytes(b"ab")
    assert objcodec.compress_file(tiny) == "skipped"
    unreadable = tmp_path / "ab" / ("c" * 62)
    unreadable.mkdir(parents=True)
    assert objcodec.is_raw_object(unreadable) is False
    short = tmp_path / "short"
    short.write_bytes(objcodec.header(objcodec.CODEC_STORED, 1, 100) + b"only this")
    assert objcodec.is_encoded(short) is False
    assert VaultClient._decoded_hash(short) == "damaged compressed data"


def test_two_paths_with_one_object_compress_it_once(repo, monkeypatch):
    monkeypatch.setenv("AV_COMPRESS", "1")
    data = weights(41)
    path = objstore.object_file(repo, digest(data))
    path.parent.mkdir(parents=True)
    path.write_bytes(data)
    stats = objstore.compress_tree_objects(repo, {"a": {"hash": digest(data)}, "b": {"hash": digest(data)}})
    assert stats == {"compressed": 1, "wrapped": 0, "skipped": 0}


def test_a_range_that_starts_after_the_first_decoded_block(db, monkeypatch):
    monkeypatch.setenv("AV_SERVER_COMPRESS", "1")
    data = weights(42, objcodec.BLOCK + 2 * 1024 * 1024)
    object_id = upload(db, data)
    start = objcodec.BLOCK + 1000
    assert b"".join(backends.LocalBackend(server_module.storage, None).open(object_id, start, 10)) == data[start:start + 10]


def test_compression_that_does_not_pay_off_sends_the_raw_bytes(db, monkeypatch, tmp_path):
    def longer(src, size, dst, stride, level=objcodec.LEVEL):
        dst.write(bytes(size + 1))
        return size + 1

    monkeypatch.setenv("AV_SERVER_COMPRESS", "0")
    monkeypatch.setenv("AV_COMPRESS", "1")
    monkeypatch.setattr(objcodec, "encode_stream", longer)
    monkeypatch.setattr(server_module.objcodec, "encode_stream", longer)  # the registry may import its own copy
    data = weights(43)
    source = tmp_path / "w"
    source.write_bytes(data)
    wire = Wire(db)
    assert wire.upload_object(source, digest(data), known_missing=True)
    assert wire.sent[0] == ({}, len(data))
    got = db.get(f"/api/objects/{digest(data)}", headers=PACKED)
    assert got.content == data and "x-av-object-encoding" not in got.headers


@pytest.mark.parametrize("chunks", [[], [b"one"], [b"one", b"two"], [bytes([i]) * 70000 for i in range(9)]])
def test_a_download_is_hashed_in_order_while_it_is_written(chunks):
    sink = io.BytesIO()
    assert VaultClient._write_hashing(iter(chunks), sink) == digest(b"".join(chunks))
    assert sink.getvalue() == b"".join(chunks)

