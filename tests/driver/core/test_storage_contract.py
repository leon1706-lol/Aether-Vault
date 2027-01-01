"""AV Driver's storage contract (python/av_sdk/storage.py): resolution, pieces, objects, errors, cancellation."""
from __future__ import annotations

import hashlib
import json
import os
import struct
import subprocess
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner

from av_sdk import storage
from av_sdk.exceptions import SDKError
from python.av_cli.main import cli

ROOT = Path(__file__).resolve().parents[3]


def av(*args: str):
    result = CliRunner().invoke(cli, list(args))
    assert result.exit_code == 0, result.output
    return result


def _safetensors(tensors: dict[str, bytes]) -> bytes:
    header, offset, blobs = {}, 0, []
    for name, data in tensors.items():
        header[name] = {"dtype": "U8", "shape": [len(data)], "data_offsets": [offset, offset + len(data)]}
        offset += len(data)
        blobs.append(data)
    head = json.dumps(header).encode()
    return struct.pack("<Q", len(head)) + head + b"".join(blobs)


@pytest.fixture
def vault(repo):
    pytest.importorskip("aether_core")
    av("config", "1")
    (repo / "train.py").write_text("print('hi')\n")
    (repo / "model.safetensors").write_bytes(_safetensors({"a": b"A" * 1_300_000, "b": b"B" * 1_100_000}))
    (repo / "weights.bin").write_bytes(os.urandom(3 * 1024 * 1024))
    av("add", ".")
    av("commit", "-m", "first", "--no-upload")
    return repo


def test_resolve_pins_a_commit_and_lists_every_file(vault):
    repo = storage.open_repository(vault)
    snap = repo.resolve("HEAD")
    assert len(snap.commit) == 64 and snap.verified and snap.timestamp > 0
    assert {"train.py", "model.safetensors", "weights.bin"} <= set(snap.files)
    for entry in snap.files.values():
        assert sum(p.size for p in entry.pieces) == entry.size
        assert [p.offset for p in entry.pieces] == sorted(p.offset for p in entry.pieces)
    assert repo.resolve(snap.commit[:12]).commit == snap.commit
    assert snap.entry("nope") is None


def test_layered_files_have_a_header_piece_and_running_offsets(vault):
    entry = storage.open_repository(vault).resolve("HEAD").files["model.safetensors"]
    assert entry.kind == "layered" and entry.pieces[0].name == "__header__" and entry.pieces[0].offset == 0
    assert entry.pieces[1].offset == entry.pieces[0].size
    assert entry.piece_at(entry.size - 1) is entry.pieces[-1] and entry.piece_at(entry.size) is None


def test_the_contract_does_not_move_when_the_branch_moves(vault):
    repo = storage.open_repository(vault)
    before = repo.resolve("HEAD")
    (vault / "train.py").write_text("print('changed')\n")
    av("add", "train.py")
    av("commit", "-m", "second", "--no-upload")
    after = repo.resolve("HEAD")
    assert after.commit != before.commit and repo.resolve(before.commit).files == before.files
    assert before.commit in repo.branches().values() or after.commit in repo.branches().values()
    assert after.parents == (before.commit,)


def test_unknown_revisions_and_non_repositories_use_published_codes(vault, tmp_path_factory):
    with pytest.raises(storage.StorageError) as caught:
        storage.open_repository(vault).resolve("no-such-ref")
    assert caught.value.code == "validation" and caught.value.reason == "unknown_revision" and caught.value.exit_code == 15
    outside = tmp_path_factory.mktemp("outside")
    with pytest.raises(storage.StorageError) as caught:
        storage.open_repository(outside)
    assert caught.value.code == "not_a_repo" and caught.value.exit_code == 10 and isinstance(caught.value, SDKError)


def test_open_repository_finds_the_root_from_a_subfolder(vault):
    (vault / "sub").mkdir()
    assert storage.open_repository(vault / "sub").root == vault.resolve()


def test_format_problem_reports_a_newer_repository(vault):
    repo = storage.open_repository(vault)
    assert repo.format_problem is None and repo.project_id is not None
    repo.config["format"] = 999
    assert "format 999" in (repo.format_problem or "")


def test_a_corrupt_commit_is_never_served(vault):
    repo = storage.open_repository(vault)
    commit = repo.resolve("HEAD").commit
    path = vault / ".av" / "commits" / f"{commit}.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["message"] = "tampered"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(storage.StorageError) as caught:
        repo.resolve(commit)
    assert caught.value.code == "integrity_failed" and caught.value.exit_code == 26 and caught.value.reason == "commit_corrupt"


def _entry(**kw):
    base = {"hash": "a" * 64, "size": 10, "type": "artifact"}
    base.update(kw)
    return base


def test_pieces_of_whole_layers_and_chunks():
    assert storage.pieces_of("f", _entry()) == ("whole", (storage.Piece("a" * 64, 0, 10),))
    kind, pieces = storage.pieces_of("f", _entry(layers=[{"hash": "b" * 64, "size": 4}, {"hash": "c" * 64, "size": 6, "name": "t"}]))
    assert kind == "layered" and [(p.offset, p.size, p.name) for p in pieces] == [(0, 4, "__header__"), (4, 6, "t")]
    kind, pieces = storage.pieces_of("f", _entry(chunks=[{"hash": "c" * 64, "size": 6, "offset": 4}, {"hash": "b" * 64, "size": 4, "offset": 0}]))
    assert kind == "chunked" and [p.offset for p in pieces] == [0, 4]


@pytest.mark.parametrize("entry,reason", [
    (_entry(layers=[{"hash": "b" * 64, "size": 4}]), "piece_sum"),
    (_entry(layers=[{"hash": "b" * 64, "size": 4}, {"hash": "c" * 64, "size": 9}]), "piece_sum"),
    (_entry(chunks=[{"hash": "b" * 64, "size": 4, "offset": 0}, {"hash": "c" * 64, "size": 6, "offset": 5}]), "piece_gap"),
    (_entry(chunks=[{"hash": "b" * 64, "size": 6, "offset": 0}, {"hash": "c" * 64, "size": 4, "offset": 4}]), "piece_gap"),
    (_entry(layers=[{"hash": "b" * 64, "size": 10}], chunks=[{"hash": "b" * 64, "size": 10, "offset": 0}]), "bad_entry"),
    (_entry(layers="x"), "bad_entry"), (_entry(layers=[{"hash": 1, "size": 10}]), "bad_entry"),
    (_entry(chunks=[{"hash": "b" * 64, "size": 10}]), "bad_entry"), (_entry(layers=[{"hash": "b" * 64, "size": True}]), "bad_entry"),
    (_entry(size=-1), "bad_entry"), (_entry(size=True), "bad_entry"), ({"size": 1}, "bad_entry"),
])
def test_inconsistent_pieces_are_integrity_failures(entry, reason):
    with pytest.raises(storage.StorageError) as caught:
        storage.pieces_of("f", entry)
    assert caught.value.code == "integrity_failed" and caught.value.reason == reason


def _commit(tree, **kw):
    return {"hash": "d" * 64, "tree": tree, "timestamp": 5, "parents": ["e" * 64, None], **kw}


def test_snapshot_from_commit_refuses_legacy_unsafe_and_malformed_trees():
    snap = storage.snapshot_from_commit(_commit({"a/b.txt": _entry(blocks="f" * 64)}), "x", verified=False)
    assert not snap.verified and snap.files["a/b.txt"].blocks == "f" * 64 and snap.parents == ("e" * 64,)
    assert storage.snapshot_from_commit({"hash": "d" * 64, "tree": {}}, "x").timestamp == 0.0
    for stamp, want in [("2026-01-01T00:00:00+00:00", 1767225600.0), ("2026-01-01T00:00:00", 1767225600.0), ("junk", 0.0),
                        (12.5, 12.5), (True, 0.0), (None, 0.0)]:
        assert storage.snapshot_from_commit({"hash": "d" * 64, "tree": {}, "timestamp": stamp}, "x").timestamp == want
    for bad, reason in [({"tree": "x"}, "bad_commit"), (_commit({"code": {}, "artifacts": {}}), "legacy_tree"),
                        (_commit({"../x": _entry()}), "unsafe_path"), (_commit({"a": "text"}), "bad_entry"),
                        (_commit({"a": _entry(layers=[{"hash": "b" * 64, "size": 1}])}), "piece_sum")]:
        with pytest.raises(storage.StorageError) as caught:
            storage.snapshot_from_commit({"hash": "d" * 64, **bad}, "x")
        assert caught.value.reason == reason


def test_local_objects_read_ranges_verify_and_fetch(vault, tmp_path):
    repo = storage.open_repository(vault)
    entry = repo.resolve("HEAD").files["weights.bin"]
    digest = entry.pieces[0].digest
    objects = repo.objects
    assert objects.has(digest) and objects.capabilities().range_reads and objects.capabilities().local
    raw = objects.raw_path_or_none(digest)
    assert raw is not None and objects.local_path(digest) == raw
    whole = b"".join(objects.read(digest))
    assert hashlib.sha256(whole).hexdigest() == digest
    assert b"".join(objects.read(digest, 5, 1000)) == whole[5:1000]
    assert b"".join(objects.read(digest, len(whole) - 3)) == whole[-3:]
    fetched = objects.fetch(digest, tmp_path / "out" / "copy", progress=lambda n: None)
    assert fetched.read_bytes() == whole and storage.verify_file(fetched, digest)
    assert not storage.verify_file(fetched, "0" * 64) and not storage.verify_file(tmp_path / "missing", digest)


def test_compressed_objects_have_no_raw_path_but_still_read_at_any_offset(vault):
    av("gc", "--compress")
    repo = storage.open_repository(vault)
    digest = repo.resolve("HEAD").files["model.safetensors"].pieces[1].digest
    assert repo.objects.raw_path_or_none(digest) is None
    whole = b"".join(repo.objects.read(digest))
    assert hashlib.sha256(whole).hexdigest() == digest
    assert b"".join(repo.objects.read(digest, 100, 4000)) == whole[100:4000]
    assert b"".join(repo.objects.read(digest, 0, 1)) == whole[:1] and b"".join(repo.objects.read(digest, len(whole) + 5)) == b""


def test_bad_ranges_digests_and_missing_objects(vault):
    objects = storage.open_repository(vault).objects
    digest = storage.open_repository(vault).resolve("HEAD").files["train.py"].pieces[0].digest
    for args in [(-1, None), (10, 5)]:
        with pytest.raises(storage.StorageError) as caught:
            list(objects.read(digest, *args))
        assert caught.value.reason == "bad_range"
    for bad in ["short", "G" * 64, "A" * 64]:
        with pytest.raises(storage.StorageError) as caught:
            objects.has(bad)
        assert caught.value.reason == "bad_digest"
    with pytest.raises(storage.StorageError) as caught:
        list(objects.read("0" * 64))
    assert caught.value.reason == "not_found"
    assert objects.raw_path_or_none("0" * 64) is None


def test_a_damaged_object_is_never_published_by_fetch(vault, tmp_path):
    objects = storage.open_repository(vault).objects
    digest = storage.open_repository(vault).resolve("HEAD").files["train.py"].pieces[0].digest
    path = objects.local_path(digest)
    path.write_bytes(b"damaged")
    dest = tmp_path / "copy"
    with pytest.raises(storage.StorageError) as caught:
        objects.fetch(digest, dest)
    assert caught.value.code == "integrity_failed" and caught.value.reason == "hash_mismatch"
    assert not dest.exists() and not list(tmp_path.glob("copy.part*"))


def test_put_stores_only_matching_bytes_once(vault):
    objects = storage.open_repository(vault).objects
    data = b"new object"
    digest = hashlib.sha256(data).hexdigest()
    assert objects.put(digest, data) is True and objects.put(digest, data) is False
    assert b"".join(objects.read(digest)) == data
    with pytest.raises(storage.StorageError) as caught:
        objects.put(digest, b"other bytes")
    assert caught.value.reason == "hash_mismatch"
    with pytest.raises(storage.StorageError):
        objects.put("zz", data)


def test_cancellation_stops_reads_and_hashing(vault, tmp_path):
    objects = storage.open_repository(vault).objects
    digest = storage.open_repository(vault).resolve("HEAD").files["weights.bin"].pieces[0].digest
    token = storage.CancelToken()
    assert not token.cancelled
    token.check()
    reader = objects.read(digest, cancel=token)
    next(reader)
    token.cancel()
    assert token.cancelled
    with pytest.raises(storage.StorageError) as caught:
        next(reader)
    assert caught.value.reason == "cancelled"
    assert not storage.verify_file(objects.local_path(digest), digest, cancel=None) is False
    with pytest.raises(storage.StorageError):
        storage.verify_file(objects.local_path(digest), digest, cancel=token)
    with pytest.raises(storage.StorageError):
        objects.fetch(digest, tmp_path / "x", cancel=token)
    assert not (tmp_path / "x").exists()


def test_verify_file_falls_back_without_the_native_module(vault, monkeypatch):
    digest = storage.open_repository(vault).resolve("HEAD").files["train.py"].pieces[0].digest
    path = storage.open_repository(vault).objects.local_path(digest)
    monkeypatch.setitem(sys.modules, "aether_core", None)
    assert storage.verify_file(path, digest)
    monkeypatch.setitem(sys.modules, "aether_core", type(sys)("aether_core"))  # no hash_file attribute
    assert storage.verify_file(path, digest)


def test_a_gc_keeps_every_object_of_a_mounted_commit(vault):
    repo = storage.open_repository(vault)
    snap = repo.resolve("HEAD")
    av("gc", "--local")
    assert all(repo.objects.has(p.digest) for e in snap.files.values() for p in e.pieces)


def test_an_open_handle_survives_compression_of_its_object(vault):
    repo = storage.open_repository(vault)
    digest = repo.resolve("HEAD").files["weights.bin"].pieces[0].digest
    reader = repo.objects.read(digest)
    first = next(reader)
    av("gc", "--compress")
    assert hashlib.sha256(first + b"".join(reader)).hexdigest() == digest


def test_the_signature_snapshot_only_changes_with_a_contract_bump():
    text = storage.dump_signatures()
    golden = ROOT / "tests" / "driver" / "core" / "storage_signatures.txt"
    # A change here is a contract change: bump CONTRACT_VERSION when it is not additive, then rewrite the file with
    # `python -c "from av_sdk import storage; open(<this file>, 'wb').write(storage.dump_signatures().encode())"`.
    assert text == golden.read_bytes().decode("utf-8").replace("\r\n", "\n")  # a checkout may convert line endings
    assert storage.CONTRACT_VERSION == (1, 0)


def test_lite_only_import_pulls_no_server_stack_and_no_driver():
    code = ("import sys\nfrom av_sdk import storage\n"
            "assert not any(m.startswith('av_driver') for m in sys.modules)\n"
            "assert 'fastapi' not in sys.modules and 'sqlalchemy' not in sys.modules\n")
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60, cwd=ROOT)  # isolation: ok - import probe
    assert result.returncode == 0, result.stderr


# ---------------------------------------------------------------------------
# the registry side
# ---------------------------------------------------------------------------

from tests.driver.stubregistry import StubRegistry  # noqa: E402


@pytest.fixture
def stub(vault):
    registry = StubRegistry(vault)
    yield registry
    registry.stop()


def test_remote_resolve_matches_the_local_snapshot(vault, stub):
    local = storage.open_repository(vault).resolve("HEAD")
    with storage.open_remote(stub.url, "demo") as remote:
        assert remote.name == "demo" and remote.branches() == {"main": local.commit}
        for ref in ("main", local.commit):
            snap = remote.resolve(ref)
            assert snap.commit == local.commit and snap.verified and snap.files == local.files
        stub.tags["v1"] = local.commit
        assert remote.resolve("v1").commit == local.commit and "v1" not in remote.branches()
        with pytest.raises(storage.StorageError) as caught:
            remote.resolve("nope")
        assert caught.value.reason == "unknown_revision"
        with pytest.raises(storage.StorageError) as caught:
            remote.resolve("e" * 64)
        assert caught.value.reason == "unknown_revision"


def test_a_row_without_its_payload_is_refused_unless_allowed(vault, stub):
    stub.drop_payload = True
    local = storage.open_repository(vault).resolve("HEAD")
    with storage.open_remote(stub.url, "demo") as remote:
        with pytest.raises(storage.StorageError) as caught:
            remote.resolve("main")
        assert caught.value.code == "integrity_failed" and caught.value.reason == "unverifiable_commit"
        snap = remote.resolve("main", allow_unverified=True)
        assert not snap.verified and snap.commit == local.commit and set(snap.files) == set(local.files)


def test_remote_ranges_fetch_only_the_requested_bytes(vault, stub, tmp_path):
    local = storage.open_repository(vault)
    digest = local.resolve("HEAD").files["weights.bin"].pieces[0].digest
    whole = b"".join(local.objects.read(digest))
    with storage.open_remote(stub.url, "demo") as remote:
        caps = remote.capabilities()
        assert caps.range_reads and caps.batch_download and caps.resume and not caps.local
        assert b"".join(remote.objects.read(digest, 100, 200)) == whole[100:200]
        assert b"".join(remote.objects.read(digest, len(whole) - 5)) == whole[-5:]
        assert b"".join(remote.objects.read(digest, len(whole) + 10)) == b""
        assert ("GET", f"/api/objects/{digest}", "bytes=100-199") in stub.requests
        assert remote.objects.has(digest) and not remote.objects.has("0" * 64)
        assert remote.objects.fetch(digest, tmp_path / "got").read_bytes() == whole
        sizes = []
        remote.objects.fetch(digest, tmp_path / "got2", progress=sizes.append)
        assert sizes and sizes[-1] == len(whole)


def test_a_registry_that_ignores_ranges_still_gives_the_right_bytes_and_is_remembered(vault, stub):
    local = storage.open_repository(vault)
    digest = local.resolve("HEAD").files["weights.bin"].pieces[0].digest
    whole = b"".join(local.objects.read(digest))
    stub.ignore_ranges = True
    with storage.open_remote(stub.url, "demo") as remote:
        assert remote.capabilities().range_reads
        assert b"".join(remote.objects.read(digest, 1_000_000, 1_000_010)) == whole[1_000_000:1_000_010]
        assert b"".join(remote.objects.read(digest, 5, 5)) == b""
        assert b"".join(remote.objects.read(digest, 7)) == whole[7:]
        assert not remote.capabilities().range_reads


def test_a_wrong_content_range_and_server_errors_are_not_trusted(vault, stub):
    digest = storage.open_repository(vault).resolve("HEAD").files["weights.bin"].pieces[0].digest
    with storage.open_remote(stub.url, "demo") as remote:
        stub.wrong_range = True
        with pytest.raises(storage.StorageError) as caught:
            list(remote.objects.read(digest, 10, 20))
        assert caught.value.reason == "unavailable_offline"
        stub.wrong_range = False
        for status, code, reason in [(401, "auth_failed", "auth_failed"), (500, "validation", "unavailable_offline")]:
            stub.status_for_objects = status
            with pytest.raises(storage.StorageError) as caught:
                list(remote.objects.read(digest))
            assert caught.value.code == code and caught.value.reason == reason
        stub.status_for_objects = 404
        with pytest.raises(storage.StorageError) as caught:
            list(remote.objects.read(digest))
        assert caught.value.reason == "not_found"
    stub.status_for_objects = 0


def test_damaged_remote_bytes_never_reach_the_destination(vault, stub, tmp_path):
    digest = storage.open_repository(vault).resolve("HEAD").files["weights.bin"].pieces[0].digest
    stub.flip_byte_in.add(digest)
    with storage.open_remote(stub.url, "demo") as remote:
        with pytest.raises(storage.StorageError) as caught:
            remote.objects.fetch(digest, tmp_path / "got")
        assert caught.value.code == "integrity_failed" and caught.value.reason == "hash_mismatch"
        assert not (tmp_path / "got").exists() and not list(tmp_path.glob("got.part*"))


def test_remote_reads_can_be_cancelled_and_validate_arguments(vault, stub, tmp_path):
    digest = storage.open_repository(vault).resolve("HEAD").files["weights.bin"].pieces[0].digest
    token = storage.CancelToken()
    with storage.open_remote(stub.url, "demo") as remote:
        with pytest.raises(storage.StorageError) as caught:
            list(remote.objects.read(digest, 5, 2))
        assert caught.value.reason == "bad_range"
        with pytest.raises(storage.StorageError):
            remote.objects.has("nope")
        reader = remote.objects.read(digest, cancel=token)
        next(reader)
        token.cancel()
        with pytest.raises(storage.StorageError) as caught:
            next(reader)
        assert caught.value.reason == "cancelled"


def test_an_old_registry_without_the_driver_block_has_no_range_promise(vault, stub):
    stub.health_driver = None
    with storage.open_remote(stub.url, "demo") as remote:
        caps = remote.capabilities()
        assert not caps.range_reads and not caps.batch_download


def test_open_remote_errors_use_published_codes(vault, stub):
    with pytest.raises(storage.StorageError) as caught:
        storage.open_remote(stub.url, "no-such-project")
    assert caught.value.code == "validation"
    with pytest.raises(storage.StorageError) as caught:
        storage.open_remote("http://example.com", "demo", credential="secret")
    assert caught.value.reason == "insecure_transport"


def test_an_unreachable_registry_reads_as_offline(vault):
    with pytest.raises(storage.StorageError) as caught:
        storage.open_remote("http://127.0.0.1:9", "demo")
    assert caught.value.code == "validation"


def test_credentials_are_only_for_their_own_server(tmp_path, monkeypatch):
    from av_engine import accounts_store

    assert storage.credential_for("http://x") is None
    monkeypatch.setattr(accounts_store, "exists", lambda: True)
    monkeypatch.setattr(accounts_store, "credential_for", lambda url, name=None: "tok" if url == "http://a" else None)
    assert storage.credential_for("http://a") == "tok" and storage.credential_for("http://b") is None
    monkeypatch.setattr(accounts_store, "credential_for", lambda url, name=None: accounts_store.LOCKED)
    with pytest.raises(storage.StorageError) as caught:
        storage.credential_for("http://a")
    assert caught.value.code == "account_locked" and caught.value.exit_code == 24


def test_frames_round_trip_and_reject_damage():
    import io

    frame = storage.frame_encode({"op": "ping", "n": 1})
    assert storage.frame_decode(io.BytesIO(frame).read) == {"op": "ping", "n": 1}
    with pytest.raises(storage.StorageError) as caught:
        storage.frame_decode(io.BytesIO(frame[:-2]).read)
    assert caught.value.reason == "bad_frame"
    with pytest.raises(storage.StorageError):
        storage.frame_decode(io.BytesIO(b"\xff\xff\xff\xff").read)
    assert storage.user_runtime_dir().name in ("aether-vault", "run")


def test_error_mapping_covers_every_client_exception():
    from av_engine import client as vc
    from av_engine import exceptions as ex

    for exc, code, reason in [
        (vc.AuthenticationError("x"), "auth_failed", "auth_failed"), (vc.AccountLockedError("x"), "account_locked", "account_locked"),
        (vc.PlanRequiredError("x"), "plan_required", "plan_required"), (vc.PolicyDeniedError("x"), "policy_denied", "policy_denied"),
        (vc.InTrashError("x"), "validation", "in_trash"), (ex.IntegrityFailedError("x"), "integrity_failed", "commit_corrupt"),
        (ex.MissingObjectError("x"), "validation", "not_found"), (ex.NetworkError("x"), "validation", "unavailable_offline"),
        (ex.InsecureTransportError("x"), "validation", "insecure_transport"), (RuntimeError("x"), "validation", "remote_error"),
        (storage.StorageError("frozen", "m", "r"), "frozen", "r"),
    ]:
        mapped = storage._remote_error(exc)
        assert (mapped.code, mapped.reason) == (code, reason)
    from av_sdk.exceptions import PolicyDeniedError
    assert storage._remote_error(PolicyDeniedError("policy_denied", "no")).code == "policy_denied"


def test_a_compressed_multi_block_object_reads_ranges_and_honours_cancel(vault):
    (vault / "big.safetensors").write_bytes(_safetensors({"a": b"A" * 12_000_000}))
    av("add", "big.safetensors")
    av("commit", "-m", "big", "--no-upload")
    av("gc", "--compress")
    repo = storage.open_repository(vault)
    digest = repo.resolve("HEAD").files["big.safetensors"].pieces[1].digest
    assert repo.objects.raw_path_or_none(digest) is None
    whole = b"".join(repo.objects.read(digest))
    assert len(whole) == 12_000_000
    assert b"".join(repo.objects.read(digest, 0, 10)) == whole[:10]
    assert b"".join(repo.objects.read(digest, 9_000_000, 9_000_100)) == whole[9_000_000:9_000_100]
    token = storage.CancelToken()
    reader = repo.objects.read(digest, cancel=token)
    next(reader)
    token.cancel()
    with pytest.raises(storage.StorageError):
        next(reader)


def test_verify_file_with_a_token_reports_a_missing_file_as_false(tmp_path):
    assert storage.verify_file(tmp_path / "missing", "0" * 64, cancel=storage.CancelToken()) is False


def test_a_commit_file_that_vanishes_after_resolution_is_an_unknown_revision(vault, monkeypatch):
    def gone(root, commit):
        raise FileNotFoundError(commit)

    monkeypatch.setattr(storage.fsutil, "find_commit_file", gone)
    with pytest.raises(storage.StorageError) as caught:
        storage.open_repository(vault).resolve("HEAD")
    assert caught.value.reason == "unknown_revision"


def test_no_account_store_means_no_credential(monkeypatch):
    from av_engine import accounts_store

    monkeypatch.setattr(accounts_store, "exists", lambda: False)
    assert storage.credential_for("http://a") is None


def test_remote_client_failures_surface_as_storage_errors(vault, stub, monkeypatch):
    with storage.open_remote(stub.url, "demo") as remote:
        def boom(*args, **kwargs):
            raise RuntimeError("socket gone")

        monkeypatch.setattr(remote.client, "object_exists", boom)
        with pytest.raises(storage.StorageError) as caught:
            remote.objects.has("a" * 64)
        assert caught.value.reason == "remote_error"
        monkeypatch.setattr(remote.client, "open_object", boom)
        with pytest.raises(storage.StorageError) as caught:
            list(remote.objects.read("a" * 64))
        assert caught.value.reason == "remote_error"
        with pytest.raises(storage.StorageError) as caught:
            list(remote.objects.read("a" * 64, 1, 5))
        assert caught.value.reason == "remote_error"


def test_an_unreadable_health_answer_means_no_promises(vault, stub):
    stub.health_driver = "broken"
    with storage.open_remote(stub.url, "demo") as remote:
        caps = remote.capabilities()
        assert not caps.range_reads and not caps.batch_download


def test_a_registry_payload_that_does_not_hash_to_the_commit_is_refused(vault, stub, monkeypatch):
    real = stub.commit_row

    def tampered(digest):
        row = real(digest)
        if row:
            import base64
            import zlib
            row["payload"] = base64.b64encode(zlib.compress(b'{"message": "forged"}')).decode()
        return row

    monkeypatch.setattr(stub, "commit_row", tampered)
    with storage.open_remote(stub.url, "demo") as remote:
        with pytest.raises(storage.StorageError) as caught:
            remote.resolve("main", allow_unverified=True)
        assert caught.value.code == "integrity_failed" and caught.value.reason == "commit_corrupt"


def test_the_registry_advertises_what_the_driver_may_ask_for():
    pytest.importorskip("fastapi")
    from av_server import server

    body = server.health_check()
    assert body["driver"] == {"range_reads": True, "batch_download": True, "workload_tokens": True, "driver_policy": True, "fabric": True}
    assert body["object_encodings"] == ["avz1"] and body["status"] == "ok"


def test_a_cancel_that_arrives_with_the_last_block_is_still_reported(vault):
    objects = storage.open_repository(vault).objects
    digest = storage.open_repository(vault).resolve("HEAD").files["train.py"].pieces[0].digest
    token = storage.CancelToken()
    reader = objects.read(digest, cancel=token)
    assert next(reader)
    token.cancel()
    with pytest.raises(storage.StorageError) as caught:
        next(reader)
    assert caught.value.reason == "cancelled"


def test_the_token_is_not_sent_to_another_host_after_a_redirect(vault, stub):
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    local = storage.open_repository(vault)
    digest = local.resolve("HEAD").files["weights.bin"].pieces[0].digest
    whole = b"".join(local.objects.read(digest))
    seen = []

    class Cdn(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            seen.append(self.headers.get("Authorization"))
            self.send_response(200)
            self.send_header("Content-Length", str(len(whole)))
            self.end_headers()
            self.wfile.write(whole)

    cdn = ThreadingHTTPServer(("localhost", 0), Cdn)  # another host name than the registry's 127.0.0.1
    threading.Thread(target=cdn.serve_forever, daemon=True).start()
    try:
        stub.redirect_objects_to = f"http://localhost:{cdn.server_address[1]}"
        with storage.open_remote(stub.url, "demo", credential="secret-token") as remote:
            assert b"".join(remote.objects.read(digest)) == whole
    finally:
        stub.redirect_objects_to = ""
        cdn.shutdown()
    assert seen == [None] and "Bearer secret-token" in stub.auth_seen  # the registry got it, the other host did not


def test_reader_scopes_are_stable_and_differ_by_credential_project_and_registry():
    first = storage.reader_scope("https://r", "p", "token")
    assert first == storage.reader_scope("https://r", "p", "token") and first.startswith("remote:") and "token" not in first
    others = [storage.reader_scope("https://r", "p", "other"), storage.reader_scope("https://r", "q", "token"),
              storage.reader_scope("https://s", "p", "token"), storage.reader_scope("https://r", "p", None)]
    assert len({first, *others}) == 5


def test_paths_and_plain_http_are_refused():
    storage.safe_paths(["a/b.txt"])
    with pytest.raises(storage.StorageError, match=r"\.\."):
        storage.safe_paths(["../escape"])
    storage.check_transport("https://registry.example.com")
    storage.check_transport("http://example.com", None)
    with pytest.raises(storage.StorageError, match="plain http"):
        storage.check_transport("http://example.com", "token")
    storage.allow_insecure("http://registry.in-cluster.invalid")
    storage.check_transport("http://registry.in-cluster.invalid", "token")

def test_a_batch_download_is_used_only_where_the_registry_offers_it():
    class Client:
        fail = False

        def download_objects_batch(self, items):
            if self.fail:
                raise RuntimeError("boom")
            return set(items)

    client = Client()
    assert storage.RemoteObjects(client, {}).download_objects_batch({"a" * 64: Path("x")}) == set()
    offered = storage.RemoteObjects(client, {"batch_download": True})
    assert offered.download_objects_batch({"a" * 64: Path("x")}) == {"a" * 64}
    client.fail = True
    with pytest.raises(storage.StorageError, match="boom"):
        offered.download_objects_batch({"a" * 64: Path("x")})
