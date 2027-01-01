"""Checksum lists for large objects: the list format, staging, the commit tree, upload and the server's rules for the key."""
import hashlib
import json
import os
import struct
from pathlib import Path

import pytest
from click.testing import CliRunner

from av_engine import blocklist
from av_cli import core
from av_cli.main import cli
from python.av_server.gc_mark import TreeRow, mark_alive
from _engine_patch import patch_engine  # noqa: E402

MIB = 1 << 20


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def test_build_and_parse_round_trip():
    hashes = [_sha(b"a"), _sha(b"b")]
    digest, data = blocklist.build("f" * 64, 2 * MIB, hashes)
    assert digest == _sha(data)
    doc = blocklist.parse(data, "f" * 64, 2 * MIB)
    assert doc and doc["sha256"] == hashes and doc["block"] == MIB
    assert blocklist.canonical(doc) == data


@pytest.mark.parametrize("mutate", [
    lambda d: d.update(av_blocks=2), lambda d: d.update(block=3), lambda d: d.update(block=True), lambda d: d.update(block=1 << 31),
    lambda d: d.update(size=-1), lambda d: d.update(size="x"), lambda d: d.update(size=True), lambda d: d.update(sha256="x"),
    lambda d: d.update(sha256=[_sha(b"a")]), lambda d: d.update(sha256=[_sha(b"a"), "XYZ"]), lambda d: d.update(sha256=[_sha(b"a"), _sha(b"b").upper()]),
])
def test_parse_refuses_a_bad_list(mutate):
    _, data = blocklist.build("f" * 64, 2 * MIB, [_sha(b"a"), _sha(b"b")])
    doc = json.loads(data)
    mutate(doc)
    assert blocklist.parse(json.dumps(doc, sort_keys=True, separators=(",", ":")).encode()) is None


def test_parse_refuses_wrong_object_size_shape_and_form():
    _, data = blocklist.build("f" * 64, 2 * MIB, [_sha(b"a"), _sha(b"b")])
    assert blocklist.parse(data, "e" * 64) is None and blocklist.parse(data, None, 5) is None
    assert blocklist.parse(b"not json") is None and blocklist.parse(b"\xff\xfe") is None and blocklist.parse(b"[1]") is None
    assert blocklist.parse(json.dumps(json.loads(data), indent=2).encode()) is None  # not the canonical bytes


def test_extra_fields_are_part_of_the_list():
    digest, data = blocklist.build("f" * 64, 0, [], {"archive": {"members": []}})
    assert blocklist.parse(data)["archive"] == {"members": []} and digest == _sha(data)


def test_wanted_follows_size_and_switch(monkeypatch):
    monkeypatch.delenv("AV_BLOCKLISTS", raising=False)
    big = blocklist.MIN_SIZE + 1
    monkeypatch.setattr(blocklist, "DEFAULT_ON", True)
    assert not blocklist.wanted(blocklist.MIN_SIZE) and blocklist.wanted(big)
    monkeypatch.setenv("AV_BLOCKLISTS", "off")
    assert not blocklist.wanted(big)
    monkeypatch.setattr(blocklist, "DEFAULT_ON", False)
    monkeypatch.delenv("AV_BLOCKLISTS")
    assert not blocklist.wanted(big)
    monkeypatch.setenv("AV_BLOCKLISTS", "on")
    assert blocklist.wanted(big)


def test_hash_region_matches_hashlib(tmp_path):
    data = os.urandom(3 * MIB + 17)
    path = tmp_path / "f.bin"
    path.write_bytes(data)
    want = [_sha(data[i:i + MIB]) for i in range(0, len(data), MIB)]
    assert blocklist.hash_region(path, 0, len(data)) == want
    assert blocklist.hash_region(path, 5, 2 * MIB) == [_sha(data[5:5 + MIB]), _sha(data[5 + MIB:5 + 2 * MIB])]
    assert blocklist.hash_region(path, 0, 0) == []
    with pytest.raises(Exception):
        blocklist.hash_region(path, 0, len(data) + 1)


def test_hash_region_without_the_native_function(tmp_path, monkeypatch):
    import aether_core

    monkeypatch.delattr(aether_core, "hash_blocks")
    data = os.urandom(MIB + 5)
    path = tmp_path / "f.bin"
    path.write_bytes(data)
    assert blocklist.hash_region(path, 0, len(data)) == [_sha(data[:MIB]), _sha(data[MIB:])]


def test_entry_digests_collects_own_and_layer_lists():
    a, b = "a" * 64, "b" * 64
    assert blocklist.entry_digests({"blocks": a, "layers": [{"blocks": b}, {"blocks": a}, {"hash": "x"}, "junk"]}) == [a, b]
    assert blocklist.entry_digests({"blocks": "short"}) == [] and blocklist.entry_digests({}) == []


@pytest.fixture
def big_repo(repo, monkeypatch):
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    monkeypatch.setenv("AV_BLOCKLISTS", "on")
    monkeypatch.setattr(blocklist, "MIN_SIZE", 2 * MIB)
    cfg = core.load_config(repo)
    cfg["lfs_threshold_mb"] = 1
    core.save_config(repo, cfg)
    return repo


def _commit(message="m"):
    result = CliRunner().invoke(cli, ["--output", "json", "commit", "-m", message, "--no-upload"])
    assert result.exit_code == 0, result.output


def _entry(repo, rel):
    return json.loads((repo / ".av" / "index").read_text())["entries"][rel]


def test_a_large_file_gets_a_list_in_the_cas_and_the_entry(big_repo):
    data = os.urandom(3 * MIB + 9)
    (big_repo / "w.dat").write_bytes(data)
    assert CliRunner().invoke(cli, ["add", "w.dat"]).exit_code == 0
    entry = _entry(big_repo, "w.dat")
    digest = entry["blocks"]
    stored = (big_repo / ".av" / "objects" / digest[:2] / digest[2:]).read_bytes()
    assert _sha(stored) == digest
    doc = blocklist.parse(stored, entry["hash"], len(data))
    assert doc["sha256"] == [_sha(data[i:i + MIB]) for i in range(0, len(data), MIB)]


def test_a_large_file_below_the_splitting_threshold_gets_a_list_too(big_repo):
    cfg = core.load_config(big_repo)
    cfg["lfs_threshold_mb"] = 50
    core.save_config(big_repo, cfg)
    (big_repo / "plain.csv").write_bytes(os.urandom(3 * MIB))
    assert CliRunner().invoke(cli, ["add", "plain.csv"]).exit_code == 0
    entry = _entry(big_repo, "plain.csv")
    assert not entry.get("layers") and entry["blocks"]


def test_a_small_file_gets_none(big_repo):
    (big_repo / "s.dat").write_bytes(os.urandom(MIB))
    CliRunner().invoke(cli, ["add", "s.dat"])
    assert "blocks" not in _entry(big_repo, "s.dat")


def test_the_commit_tree_carries_the_key_and_staging_again_keeps_the_entry(big_repo):
    (big_repo / "w.dat").write_bytes(os.urandom(3 * MIB))
    CliRunner().invoke(cli, ["add", "w.dat"])
    _commit()
    first = _entry(big_repo, "w.dat")
    assert first["blocks"]
    head = (big_repo / ".av" / "refs" / "heads" / "main").read_text().strip()
    commit = json.loads((big_repo / ".av" / "commits" / f"{head}.json").read_text())
    assert commit["tree"]["w.dat"]["blocks"] == first["blocks"]


def test_restaging_identical_bytes_does_not_add_a_list_to_an_old_entry(big_repo):
    (big_repo / "w.dat").write_bytes(os.urandom(3 * MIB))
    CliRunner().invoke(cli, ["add", "w.dat"])
    idx = json.loads((big_repo / ".av" / "index").read_text())
    idx["entries"]["w.dat"].pop("blocks")
    idx["entries"]["w.dat"]["mtime_ns"] = 0
    (big_repo / ".av" / "index").write_text(json.dumps(idx))
    CliRunner().invoke(cli, ["add", "w.dat"])
    assert "blocks" not in _entry(big_repo, "w.dat")


def test_a_failing_list_never_fails_staging(big_repo, monkeypatch):
    monkeypatch.setattr(blocklist, "hash_region", lambda *a, **k: (_ for _ in ()).throw(OSError("disk")))
    (big_repo / "w.dat").write_bytes(os.urandom(3 * MIB))
    assert CliRunner().invoke(cli, ["add", "w.dat"]).exit_code == 0
    assert "blocks" not in _entry(big_repo, "w.dat")


def test_layers_over_the_limit_get_their_own_lists(big_repo):
    data = os.urandom(5 * MIB)
    path = big_repo / "m.dat"
    path.write_bytes(data)
    layers = [{"name": "a", "hash": _sha(data[:3 * MIB]), "size": 3 * MIB}, {"name": "b", "hash": _sha(data[3 * MIB:]), "size": 2 * MIB - 1}]
    layers[1]["size"] = 2 * MIB
    assert core._attach_blocklists(big_repo, path, "f" * 64, len(data), layers, []) is None
    assert layers[0]["blocks"] and "blocks" not in layers[1] or layers[1]["blocks"]
    digest = layers[0]["blocks"]
    stored = (big_repo / ".av" / "objects" / digest[:2] / digest[2:]).read_bytes()
    assert blocklist.parse(stored, layers[0]["hash"], 3 * MIB)["sha256"][0] == _sha(data[:MIB])
    assert core._attach_blocklists(big_repo, path, "f" * 64, len(data), [], [{"hash": "c"}]) is None


def test_the_list_object_is_uploaded_with_the_tree(big_repo):
    (big_repo / "w.dat").write_bytes(os.urandom(3 * MIB))
    CliRunner().invoke(cli, ["add", "w.dat"])
    entry = _entry(big_repo, "w.dat")
    tree = {"w.dat": {"hash": entry["hash"], "size": entry["size"], "type": entry["type"], "blocks": entry["blocks"]}}
    checked, sent = [], []

    class Client:
        def batch_check_objects(self, hashes):
            checked.extend(hashes)
            return []

        def upload_object(self, path, digest, known_missing=False):
            sent.append(digest)
            return True

    assert core.upload_commit_objects(big_repo, Client(), tree)
    assert entry["blocks"] in checked and entry["blocks"] in sent and entry["hash"] in sent


def test_the_garbage_collector_keeps_lists():
    rows = [TreeRow("t", "root", None, "obj", [{"hash": "L", "blocks": "BL"}], [], "BF")]
    alive, _, _ = mark_alive(rows, [("t", "root")])
    assert alive["t"] == {"obj", "L", "BL", "BF"}


def test_stash_and_pop_keep_the_list_of_a_staged_file(big_repo):
    (big_repo / "w.dat").write_bytes(os.urandom(3 * MIB))
    CliRunner().invoke(cli, ["add", "w.dat"])
    _commit()
    (big_repo / "w.dat").write_bytes(os.urandom(3 * MIB))
    CliRunner().invoke(cli, ["add", "w.dat"])
    staged = _entry(big_repo, "w.dat")["blocks"]
    assert CliRunner().invoke(cli, ["stash", "push"]).exit_code == 0
    assert CliRunner().invoke(cli, ["stash", "pop"]).exit_code == 0
    assert _entry(big_repo, "w.dat")["blocks"] == staged


def test_the_server_accepts_the_key_and_refuses_a_bad_one():
    from python.av_server.server import _file_entry, tree_problem

    good = {"a.dat": {"hash": "a" * 64, "size": 5, "type": "artifact", "blocks": "b" * 64,
                      "layers": [{"hash": "c" * 64, "blocks": "d" * 64}]}}
    assert tree_problem(good) is None
    assert tree_problem({"a.dat": {**good["a.dat"], "blocks": "nope"}}) == "entry 'a.dat': invalid blocks"
    assert "invalid checksum list" in tree_problem({"a.dat": {"hash": "a" * 64, "layers": [{"hash": "c" * 64, "blocks": 5}]}})
    assert _file_entry("a.dat", good["a.dat"])["blocks"] == "b" * 64
    assert "blocks" not in _file_entry("a.dat", {"hash": "a" * 64})  # the entry's tree hash stays what it was


def test_native_hash_blocks_refuses_bad_input(tmp_path):
    import aether_core

    path = tmp_path / "f.bin"
    path.write_bytes(b"abc")
    with pytest.raises(ValueError):
        aether_core.hash_blocks(str(path), 0, 3, 0)
    with pytest.raises(RuntimeError, match="not found"):
        aether_core.hash_blocks(str(tmp_path / "missing"), 0, 3, 1)
    with pytest.raises(RuntimeError, match="outside"):
        aether_core.hash_blocks(str(path), 2, 5, 1)
    with pytest.raises(RuntimeError, match="outside"):
        aether_core.hash_blocks(str(path), 9, 0, 1)
    assert aether_core.hash_blocks(str(path), 3, 0, 1) == []
    assert aether_core.hash_blocks(str(path), 0, 3, 2) == [_sha(b"ab"), _sha(b"c")]


def _fsck(args=()):
    result = CliRunner().invoke(cli, ["--output", "json", "fsck", *args])
    body = json.loads(result.output)
    return result.exit_code, (body["data"] if body["ok"] else body["data"] or body["error"])


def _list_path(repo, digest):
    return repo / ".av" / "objects" / digest[:2] / digest[2:]


def test_fsck_checks_lists_and_never_calls_a_bad_one_damage(big_repo):
    (big_repo / "w.dat").write_bytes(os.urandom(3 * MIB))
    CliRunner().invoke(cli, ["add", "w.dat"])
    _commit()
    entry = _entry(big_repo, "w.dat")
    code, data = _fsck()
    assert code == 0 and data["lists"] == {"checked": 1, "missing": [], "invalid": []}
    # the data changed underneath an intact list: the list no longer matches it
    obj = _list_path(big_repo, entry["hash"])
    raw = bytearray(obj.read_bytes())
    raw[0] ^= 1
    obj.write_bytes(bytes(raw))
    code, data = _fsck(["--quick"])
    assert code == 0 and data["lists"]["invalid"] == [] and data["sound"]
    # a list that is gone is "can be rebuilt", not missing data
    _list_path(big_repo, entry["blocks"]).unlink()
    code, data = _fsck(["--quick"])
    assert code == 0 and data["sound"] and data["lists"]["missing"][0]["id"] == entry["blocks"]


def test_fsck_flags_a_list_that_does_not_describe_its_object(big_repo):
    (big_repo / "w.dat").write_bytes(os.urandom(3 * MIB))
    CliRunner().invoke(cli, ["add", "w.dat"])
    _commit()
    entry = _entry(big_repo, "w.dat")
    digest, data = blocklist.build("f" * 64, 3 * MIB, [_sha(b"x")] * 3)  # a valid list, for another object
    path = _list_path(big_repo, entry["blocks"])
    path.write_bytes(data)
    code, report = _fsck(["--quick"])
    assert report["lists"]["invalid"] and report["lists"]["invalid"][0]["detail"] == "does not describe this object"
    del digest


def test_fsck_flags_blocks_that_differ_from_the_data(big_repo):
    (big_repo / "w.dat").write_bytes(os.urandom(3 * MIB))
    CliRunner().invoke(cli, ["add", "w.dat"])
    _commit()
    entry = _entry(big_repo, "w.dat")
    _digest, data = blocklist.build(entry["hash"], 3 * MIB, [_sha(b"x")] * 3)
    # keep the list's own id honest by pointing the entry's recorded list at the new bytes
    new = _sha(data)
    _list_path(big_repo, new).parent.mkdir(exist_ok=True)
    _list_path(big_repo, new).write_bytes(data)
    index = json.loads((big_repo / ".av" / "index").read_text())
    index["entries"]["w.dat"]["blocks"] = new
    (big_repo / ".av" / "index").write_text(json.dumps(index))
    result = blocklist.check_lists(big_repo, [{"w.dat": {**entry, "blocks": new}}], quick=False)
    assert result["invalid"] and result["invalid"][0]["detail"].startswith("block hashes differ")
    assert blocklist.check_lists(big_repo, [{"w.dat": {**entry, "blocks": new}}], quick=True)["invalid"] == []


def test_check_lists_skips_odd_entries_and_checks_layers_once(big_repo):
    assert blocklist.check_lists(big_repo, [{"a": "legacy-hash", "b": {"hash": "x"}}]) == {"checked": 0, "missing": [], "invalid": []}
    entry = {"hash": "a" * 64, "size": 1, "layers": [{"hash": "b" * 64, "size": 1, "blocks": "c" * 64}, "junk"]}
    out = blocklist.check_lists(big_repo, [{"p": entry}, {"q": entry}])
    assert len(out["missing"]) == 1


def test_a_gguf_file_carries_its_tensor_index(big_repo, monkeypatch):
    """However the file is split, its list says where each tensor is, and a reader needs no header parse to find one."""
    from av_driver.data.gguf import from_stored, open_gguf
    from av_sdk import storage
    from tests.test_gguf_layers import gguf

    data = gguf([("first", os.urandom(2 * MIB)), ("second", os.urandom(MIB))])
    (big_repo / "m.gguf").write_bytes(data)
    assert CliRunner().invoke(cli, ["add", "m.gguf"]).exit_code == 0
    entry = _entry(big_repo, "m.gguf")
    assert entry["layers"] and entry["blocks"]
    digest = entry["blocks"]
    doc = blocklist.parse((big_repo / ".av" / "objects" / digest[:2] / digest[2:]).read_bytes(), entry["hash"], len(data))
    start, rows = doc["gguf"]
    assert [row[0] for row in rows] == ["first", "second"] and rows[0][3] == start
    _commit()
    snapshot = storage.open_repository(big_repo).resolve("HEAD")

    def read(wanted, size, offset, length):
        return (big_repo / ".av" / "objects" / wanted[:2] / wanted[2:]).read_bytes()[offset:offset + length]

    parsed = open_gguf(snapshot, "m.gguf", read)
    monkeypatch.setattr(storage, "gguf_tensors", lambda header: pytest.fail("the header was parsed"))
    indexed = open_gguf(snapshot, "m.gguf", read, lambda found: doc["gguf"])
    assert indexed.tensors == parsed.tensors and list(indexed.tensors) == ["first", "second"]
    assert from_stored([start, rows]) is not None


@pytest.mark.parametrize("index", [None, [], ["0", []], [0, {}], [0, [["a", 0, [1]]]], [0, [[1, 0, [1], 0]]], [0, [["a", 0, 1, 0]]],
                                   [0, [["a", 0, [1, 1, 1, 1, 1], 0]]], [0, [["a", -1, [1], 0]]], [0, [["a", 0, [1.5], 0]]]])
def test_a_tensor_index_that_is_not_as_it_should_be_is_ignored(index):
    from av_driver.data.gguf import from_stored

    assert from_stored(index) is None


def test_no_index_for_a_header_nobody_could_read(tmp_path, monkeypatch):
    from tests.test_gguf_layers import gguf

    path = tmp_path / "m.gguf"
    path.write_bytes(b"not a model at all")
    assert blocklist.gguf_index(path) is None
    assert blocklist.gguf_index(tmp_path / "absent.gguf") is None
    path.write_bytes(gguf([("a", b"x" * 64)], alignment=24))
    assert blocklist.gguf_index(path) is None
    path.write_bytes(gguf([("a", b"x" * 64)]))
    monkeypatch.setattr(blocklist, "FIRST_HEADER", 16)  # the header is read in growing steps
    assert blocklist.gguf_index(path)[1][0][0] == "a"
    monkeypatch.setattr(blocklist, "MAX_HEADER", 16)
    assert blocklist.gguf_index(path) is None


def test_an_export_takes_the_checksum_lists_along():
    from av_areas.governance.service import archive

    whole, layer, part = "a" * 64, "b" * 64, "c" * 64
    commits = [{"tree": {"big.bin": {"hash": "d" * 64, "blocks": whole},
                         "m.safetensors": {"hash": "e" * 64, "layers": [{"hash": part, "size": 1, "blocks": layer}]}}},
               {"tree": None}, {"tree": {"code": {"a.py": "f" * 64}}}]
    assert archive._collect_checksum_lists(commits) == {whole, layer}
    assert not archive._collect_checksum_lists(commits) & archive._collect_exportable_object_hashes(commits[:1])


@pytest.mark.parametrize("environment,repository,expected", [
    (None, None, True), (None, "on", True), (None, "off", False), ("on", "off", True), ("off", "on", False)])
def test_the_environment_wins_over_the_repository_setting(monkeypatch, environment, repository, expected):
    from av_engine import blocklist

    monkeypatch.delenv("AV_BLOCKLISTS", raising=False)
    if environment:
        monkeypatch.setenv("AV_BLOCKLISTS", environment)
    assert blocklist.enabled(repository) is expected
    assert blocklist.wanted(blocklist.MIN_SIZE + 1, repository) is expected and not blocklist.wanted(1, repository)


def test_layer_lists_are_skipped_for_a_header_nobody_could_read(tmp_path, monkeypatch):
    from av_engine import blocklist
    from av_cli import core

    monkeypatch.setattr(blocklist, "wanted", lambda size, setting: True)
    monkeypatch.setattr(blocklist, "MAX_HEADER", 1024)
    path = tmp_path / "m.safetensors"
    for content in ((2048).to_bytes(8, "little"), (4).to_bytes(8, "little") + b"nope"):
        path.write_bytes(content)
        assert core._start_layer_blocklists(tmp_path, path) == {}


def _blocks(data: bytes) -> list[str]:
    return [hashlib.sha256(data[i:i + (1 << 20)]).hexdigest() for i in range(0, len(data), 1 << 20)]


@pytest.mark.parametrize("size", [1, (1 << 20) - 1, 1 << 20, (1 << 20) + 1, 40 << 20])
def test_the_copy_lists_the_blocks_of_what_it_copied(tmp_path, size):
    aether_core = pytest.importorskip("aether_core")
    data = os.urandom(size)
    (tmp_path / "from").write_bytes(data)
    whole, listed = aether_core.hash_and_copy_blocks(str(tmp_path / "from"), str(tmp_path / "to"))
    assert whole == hashlib.sha256(data).hexdigest() and listed == _blocks(data)
    assert (tmp_path / "to").read_bytes() == data
    assert aether_core.hash_and_copy(str(tmp_path / "from"), str(tmp_path / "again")) == whole
    with pytest.raises(RuntimeError):
        aether_core.hash_and_copy_blocks(str(tmp_path / "missing"), str(tmp_path / "to"))


@pytest.mark.parametrize("cap", [1 << 20, 64 << 20])  # a layer streamed to disk, and one gathered in memory
def test_staging_lists_each_large_layer_from_its_own_reads(tmp_path, cap):
    aether_core = pytest.importorskip("aether_core")
    sizes = [3, (17 << 20) + 5, 2 << 20, (33 << 20)]
    offsets = [sum(sizes[:i]) for i in range(len(sizes) + 1)]
    header = json.dumps({f"t{i}": {"dtype": "U8", "shape": [n], "data_offsets": [offsets[i], offsets[i + 1]]}
                         for i, n in enumerate(sizes)}).encode()
    body = os.urandom(offsets[-1])
    data = struct.pack("<Q", len(header)) + header + body
    path = tmp_path / "m.safetensors"
    path.write_bytes(data)
    over = 16 << 20
    staged = aether_core.stage_safetensors(str(path), str(tmp_path / "objects"), cap, over)
    assert staged["whole_hash"] == hashlib.sha256(data).hexdigest()
    listed = 0
    for part in staged["parts"]:
        region = data[part["offset"]:part["offset"] + part["size"]]
        assert part["hash"] == hashlib.sha256(region).hexdigest()
        if part["size"] > over:
            assert part["blocks"] == _blocks(region)
            listed += 1
        else:
            assert "blocks" not in part
    assert listed == 2
    assert all("blocks" not in part for part in aether_core.stage_safetensors(str(path), str(tmp_path / "other"), cap)["parts"])


def test_lists_beside_a_split_are_started_only_for_a_readable_header_and_large_tensors(big_repo, monkeypatch):
    def write(header: bytes, body: bytes = b"") -> Path:
        path = big_repo / "m.safetensors"
        path.write_bytes(len(header).to_bytes(8, "little") + header + body)
        return path

    body = os.urandom(3 * MIB + 10)
    good = json.dumps({"__metadata__": {}, "big": {"data_offsets": [0, 3 * MIB]}, "small": {"data_offsets": [3 * MIB, 3 * MIB + 10]}})
    path = write(good.encode(), body)
    started = core._start_layer_blocklists(big_repo, path)
    assert [size for _at, size in started] == [3 * MIB] and len(started[(8 + len(good), 3 * MIB)].result()) == 3
    assert core._start_layer_blocklists(big_repo, write(b"not json", body)) == {}
    monkeypatch.setattr(blocklist, "MAX_HEADER", 4)
    assert core._start_layer_blocklists(big_repo, path) == {}
    monkeypatch.setenv("AV_BLOCKLISTS", "off")
    assert core._start_layer_blocklists(big_repo, path) == {}
    assert core._start_blocklist(big_repo, path, path.stat().st_size) is None


def test_a_layer_split_without_the_fused_pass_still_gets_lists(big_repo, monkeypatch):
    header = json.dumps({"w": {"dtype": "U8", "shape": [3 * MIB], "data_offsets": [0, 3 * MIB]}}).encode()
    (big_repo / "m.safetensors").write_bytes(len(header).to_bytes(8, "little") + header + os.urandom(3 * MIB))
    patch_engine(monkeypatch, "_fused_staging_enabled", lambda: False)
    assert CliRunner().invoke(cli, ["add", "m.safetensors"]).exit_code == 0
    entry = _entry(big_repo, "m.safetensors")
    assert [bool(layer.get("blocks")) for layer in entry["layers"]] == [False, True]  # the header part is small


def test_a_hash_known_from_a_split_that_found_no_parts_is_kept(tmp_path, monkeypatch):
    target = tmp_path / "empty.safetensors"
    data = struct.pack("<Q", 2) + b"{}"
    target.write_bytes(data)

    class Splitter:
        def stage_safetensors(self, *args):
            return {"whole_hash": _sha(data), "parts": []}

    patch_engine(monkeypatch, "_get_aether_core", lambda: Splitter())
    patch_engine(monkeypatch, "_fused_staging_enabled", lambda: True)
    (tmp_path / ".av" / "objects").mkdir(parents=True)
    staged = core._compute_stage_result(tmp_path, 1, target, target.name, "artifact", None)
    assert staged["hash"] == _sha(data) and not staged["layers"] and not staged["chunks"]
